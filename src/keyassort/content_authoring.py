"""Server-side sequential authoring over frozen retained sources.

The pipeline is deliberately explicit: it chunks every selected clean body,
accepts a reading checkpoint only after a valid response for every chunk,
builds a query-disposing outline, then writes commissioned sections one at a
time.  The LLM is an injected transport; it gets no tools and cannot choose a
file path.  Deterministic structure checks are separate from the model's
self-check, and a blocked self-check never becomes success.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping

from .content import ContentService, replace_retrying
from .content_artifacts import ArtifactService
from .content_cards import TariffCardIndex
from .content_llm import (
    ChatResult,
    FakeChatTransport,
    LLMError,
    encode_chat_request,
    fits_call,
    profile_digest,
)
from .content_paragraphs import ParagraphIndex
from .content_dispose import DisposeStage
from .content_corpus import CorpusStage
from .content_writing import WritingStage
from .content_review import ReviewStage
from .content_reach import ReachStage
from .content_reading_stage import ReadingStage
from .content_sources import SourceError, SourceStore
from .content_authoring_common import (  # noqa: F401
    AuthoringBlocked,
    AuthoringError,
    AuthoringResponseError,
    AuthoringVersionMismatch,
    REFUSAL_RULE_CODES,
    RETRIEVE_LINE_RE,
    CHUNK_CHARS,
    CORPUS_PRODUCTS,
    READING_FREE_FIELDS,
    READING_VERSION,
    REVIEW_RULE_VERSION,
    STAGE_VERSIONS,
    _PRODUCT_PROMISE_RE,
    _SENTENCE_SPLIT_RE,
    _byline,
    _canonical,
    _chunks,
    _condition_owner,
    _digest,
    _input_bytes,
    _intent_groups,
    _markdown_free,
    _messages,
    _neighbour_pages,
    _reading_assessment,
    _resolves_in_card,
    _review_brief,
    _row_phrase,
    _source_identity,
    accept_rows,
    render_parts,
)



__all__ = [
    "AuthoringBlocked",
    "AuthoringError",
    "AuthoringPaused",
    "AuthoringPipeline",
    "AuthoringSaveFailed",
    "AuthoringVersionMismatch",
    "write_authoring_checkpoint",
]

PROMPT_VERSION = "content-authoring-9"
# Контракты этапов версионируются отдельно от текста промптов: смена правил
# вычитки не должна оплачивать повторное чтение источников.
VERSION_STAGES = ("reading", "evidence", "ranking", "draft", "review")
# Чтение и его доказательства зависят только от READING_VERSION и тел источников.
VERSION_READING_STATE = ("checkpoints", "assessments", "evidence")
# Производные состояния, которые не переживают смену версии этапа. Значение —
# пустое состояние ключа: удалять его нельзя, код читает их напрямую.
# Рубрики брифа, которые нужны каждому разделу; незнакомая рубрика — ручное
# требование, поэтому тогда отдаётся полный бриф.
# Повторённая фактура вокруг тела: адреса источников и цитаты уже приходят
# отдельно, поэтому в срезе этот блок не нужен (при переполнении он уходит
# первым). Незнакомая рубрика остаётся ручным требованием и возвращает бриф.
# text-quality: бриф несёт блок правил типа (~2 КБ) — кусок вычитки вырос.
SELF_CHECK_INPUT_BYTES = 24576
# A billed answer with unusable evidence is re-asked for the same chunk before
# the whole source is failed; the alternative is discarding every accepted chunk.
# One durable row per model call: bytes, counts, reservation and real usage.
STAGE_TRACE_LIMIT = 200
# Числовая тень: фактические out этапов переживают задачу (формула версии).
OUTPUT_STATS_VERSION = 2
# Правила отказов: счётчики верифицированных отказов переживают задачу.
FAILURE_RULES_VERSION = 1
# Сколько чистых проходов этапа подряд держат код вне recall.
RECALL_CLEAN_RUNS = 3
# Табло прогона: только числа (run-report.json/md).
RUN_REPORT_VERSION = 1
# One answer cannot hold an outline plus a disposition for every result row of a
# real set; above this many rows the rows are disposed in separate batches.
OUTLINE_ROW_BUDGET = 60
# A real result set, where one section must not absorb every row unnoticed.
# Two repair rounds, then the best text plus its defect manifest (П4).
MAX_REPAIR_ROUNDS = 2
# Вердикт по всей статье — не короткая строка: 900 токенов его режут, дважды
# подряд резало и 24 576. Запас — потолок профиля r5; вход вычитки (93 096 на r5)
# при нём всё ещё сходится с окном 130 000.
# Answers allowed for one row-disposition pass before the rest is closed off.
# A packet is asked again as it is; this many stalls in a row mean the answer
# shape itself is the problem, not the size of the question.
# A checkpoint written before A returned a question map has one row per unit.
# KA-AUTO-04: типы утверждений, которые backend различает и допускает в evidence.
_SECTION_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s", re.MULTILINE)
# A heading may sit inside a Markdown container: real pricing pages write
# "*   ## Start Free", so a list or quote marker is not part of the heading.
# A body heading a section must not repeat: plain ATX lines only.
# Y shows a found line with the rest of its tariff card; these bound that list.
# Y shows the whole card that owns a hit, then packs cards and ranked registry
# entries into one allowance measured by the transport's own counter.
# One number for packing and for the call itself: a chunk is packed to fit its
# own answer, so the same reservation decides both steps.
# Deterministic cards shown per named product before any text search runs.
# Fabricated facts to refuse: prices/currency and firsthand-experience claims.
# KA-AUTO-04: собственное продуктовое обещание («our product can …»), которое
# нельзя подтвердить ни одним product_fact из прочитанных внешних источников.


# Отношения между разделами: общий продукт/тариф, сравнение, изменённое
# значение или вывод. Совпадение evidenceId само по себе — ко-сигнал, а не
# основание для повторной оплаты проверки независимого раздела.
# Слова, которые встречаются в любом теле и потому не связывают разделы.


class AuthoringPaused(AuthoringError):
    """A pause/cancel command was observed between LLM calls."""


class AuthoringSaveFailed(AuthoringError):
    """A received authoring result could not be written to the local checkpoint.

    The provider answer was already received (and possibly billed) before the
    local write failed, so ``retained`` keeps the produced state for a
    local-save recovery.  The already-received answer must not be requested
    from the provider again just because the checkpoint write failed
    (KA-AUTO-06).  Delivery, billing and result persistence are separate
    facts and are reported separately.
    """

    def __init__(self, message: str, retained: Mapping[str, Any]) -> None:
        super().__init__(message)
        self.retained = dict(retained)


def stage_input_digest(prompt_version: str, messages: list[dict[str, str]]) -> str:
    """Fingerprint of one stage's exact input, bound to its prompt version.

    A received answer is replayed only when the stage asks with this same
    input: a changed prompt or a changed chunk must ask the provider again
    instead of reusing somebody else's answer.
    """
    return _digest(_canonical([str(prompt_version), messages]))


def _render_run_report(report: dict, events: list | None = None) -> str:
    """Автопромпт диагноста: табло числами, готовое к передаче в разбор."""

    def per_stage(prefix: str, values: dict) -> str:
        if not values:
            return prefix + " -"
        flat = prefix + " " + ", ".join(f"{k} {v}" for k, v in sorted(values.items()))
        return flat

    flat_refusals = {
        stage + "/" + code: count
        for stage, codes in (report.get("refusals") or {}).items()
        for code, count in (codes or {}).items()
    }
    lines = [
        "# Отчёт прогона",
        "taskId: %s pageId: %s prompt: %s"
        % (
            report.get("taskId"),
            report.get("pageId"),
            report.get("promptVersion"),
        ),
        per_stage("Вызовы:", report.get("calls") or {}),
        per_stage("Токены in:", report.get("inTokens") or {}),
        per_stage("Токены out:", report.get("outTokens") or {}),
        per_stage("Секунды:", report.get("seconds") or {}),
        per_stage("Обрезки (finish=length):", report.get("truncated") or {}),
        per_stage("Подъёмы капов:", report.get("floorLifts") or {}),
        per_stage("Salvage:", report.get("salvage") or {}),
        per_stage("Отказы (код=счёт):", flat_refusals),
    ]
    density = report.get("density") or {}
    if density:
        lines.append(
            "Тошнота (слово статья/база=кратность): "
            + ", ".join(
                f"{word} {entry.get('article')}/{entry.get('base')}"
                + (
                    f"={entry.get('ratio')}x"
                    if entry.get("ratio") is not None
                    else " (нет в источниках)"
                )
                for word, entry in sorted(
                    density.items(), key=lambda kv: -int(kv[1].get("count") or 0)
                )
            )
        )

    page_type = report.get("pageType") or {}
    if page_type:
        intents = ", ".join(
            f"{key} {round(float(value), 2)}"
            for key, value in sorted(
                (page_type.get("intents") or {}).items(), key=lambda kv: -kv[1]
            )
        )
        lines.append(
            "Тип страницы: "
            + f"{page_type.get('site') or '-'} / {page_type.get('page') or '-'}"
            + (f" [{intents}]" if intents else "")
        )

    water = report.get("water") or {}
    if water:
        lines.append(
            "Вода: абзацев %d, удалить %d, сжать %d, обогатить %d; "
            "плотность статьи %s против базы %s"
            % (
                int(water.get("paragraphs") or 0),
                int(water.get("delete") or 0),
                int(water.get("compress") or 0),
                int(water.get("enrich") or 0),
                water.get("article"),
                water.get("base"),
            )
        )

    reach = report.get("reach") or {}
    if reach:
        lines.append(
            "Reach: запросов %d, страниц %d, улик %d, отказов %d"
            % (
                int(reach.get("queries") or 0),
                int(reach.get("pages") or 0),
                int(reach.get("evidence") or 0),
                int(reach.get("refusals") or 0),
            )
        )

    if events:
        lines.append("События отказов (последние %d):" % len(events))
        for item in events:
            detail = ", ".join(
                f"{key}={value}"
                for key, value in item.items()
                if key not in ("stage", "reason") and value
            )
            lines.append(
                f"- [{item.get('stage')}] {item.get('reason')}"
                + (f" | {detail}" if detail else "")
            )
    lines += [
        "",
        "Диагносту: найди этап с максимумом обрезок/отказов/подъёмов и предложи, "
        "как снизить их цену при том же критерии победы (реестр без лжи, "
        "blocked != passed).",
    ]
    return "\n".join(lines) + "\n"


def _atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=".tmp-", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        replace_retrying(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_authoring_checkpoint(path: Path, state: Mapping[str, Any]) -> None:
    """Persist an authoring checkpoint (used by local-save recovery)."""
    _atomic_json(path, state)


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AuthoringError(f"cannot read authoring checkpoint: {exc}") from exc
    if not isinstance(value, dict):
        raise AuthoringError("authoring checkpoint must be an object")
    return value


# A card label is often a call to action: "Start Free" and "Get Pro" name the
# plan by its last word, and the verb is not part of the plan name.


def _selection_evidence(item: Mapping[str, Any]) -> bool:
    """Y additions carry their own origin; reading records never do."""
    origin = item.get("origin")
    if origin is not None:
        return origin == "selection"
    return item.get("paragraphId") is not None


def _json_object(text: str, stage: str) -> dict[str, Any]:
    # text-quality 4.3: писатель вправе попросить чанки строкой RETRIEVE до JSON.
    value = RETRIEVE_LINE_RE.sub("", str(text or "")).strip()
    if value.startswith("```"):
        value = value.strip("`")
        if value.startswith("json"):
            value = value[4:].lstrip()
        value = value.rstrip("`").strip()
    try:
        # Модель кладёт сырые переводы строк внутри строки JSON: strict=False
        # их принимает, а строгий разбор убивал прогон на готовом разделе.
        payload, end = json.JSONDecoder(strict=False).raw_decode(value)
    except json.JSONDecodeError as exc:
        raise AuthoringResponseError(
            f"{stage}: LLM response is not JSON: {exc}"
        ) from exc
    trailing = value[end:].strip()
    if trailing:
        # Models append a trailing note or a second object; the first complete
        # object is the answer, but only when the rest carries no JSON value.
        if trailing[0] in "{[":
            raise AuthoringResponseError(
                f"{stage}: LLM response has more than one JSON value"
            )
    if not isinstance(payload, dict):
        raise AuthoringResponseError(f"{stage}: LLM response must be an object")
    return payload


_BODY_STATUS_RANK = {"complete": 2, "partial": 1, "shell": 0}


def _dominant(values: list[str]) -> str:
    counts: dict[str, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return max(counts, key=lambda key: (counts[key], key))


def _aggregate_assessment(
    chunk_assessments: Mapping[int, dict[str, Any]],
) -> dict[str, Any]:
    """Один assessment на всё тело: worst body status, comparable = все true."""
    items = [chunk_assessments[index] for index in sorted(chunk_assessments)]
    if not items:
        raise AuthoringError("no chunk assessment to aggregate")
    result = {
        "language": _dominant([item["language"] for item in items]),
        "comparable": all(item["comparable"] for item in items),
        "relevance": _dominant([item["relevance"] for item in items]),
        "bodyStatus": min(
            (item["bodyStatus"] for item in items),
            key=lambda status: _BODY_STATUS_RANK[status],
        ),
        "chunkCount": len(items),
    }
    for field in READING_FREE_FIELDS:
        result[field] = _dominant([item[field] for item in items])
    return result


def repair_groups(
    review: Mapping[str, Any], section_ids: set[str]
) -> dict[str, list[str]]:
    """Address one repair per defective section.

    A defect manifest (passed_with_defects) is as repairable as a refusal; the
    only unusable input is a verdict with no findings at all.
    """
    result, issues = review.get("result"), review.get("issues")
    if result == "passed" and issues == []:
        return {}
    if result not in ("blocked", "passed_with_defects"):
        raise AuthoringError("inconsistent review result")
    if not isinstance(issues, list) or not issues:
        raise AuthoringError("inconsistent review result")
    groups: dict[str, list[str]] = {}
    for issue in issues:
        if not isinstance(issue, dict):
            raise AuthoringError("finding has no section address")
        sid, message = issue.get("sectionId"), issue.get("problem")
        if not isinstance(sid, str) or sid not in section_ids:
            raise AuthoringError("unknown section in finding")
        if not isinstance(message, str) or not message.strip():
            raise AuthoringError("empty finding")
        finding = message.strip()
        sentence = str(issue.get("sentence") or "").strip()
        if sentence:
            # Точный адрес предложения: правка меняет его, а не раздел целиком.
            finding += f' Sentence at fault: "{sentence}"'
        groups.setdefault(sid, []).append(finding)
    return groups


class AuthoringPipeline(
    ReviewStage, WritingStage, CorpusStage, DisposeStage, ReadingStage, ReachStage
):
    """Reading -> evidence -> outline/brief -> sections -> self-check."""

    def __init__(
        self,
        project: Any,
        task: Mapping[str, Any],
        *,
        transport: Any,
        prompt_version: str = PROMPT_VERSION,
        control: Any | None = None,
        budget: Any | None = None,
    ) -> None:
        self.project = project
        self.task = dict(task)
        self.transport = transport
        self.prompt_version = prompt_version
        self.control = control
        self.budget = budget
        self.content = ContentService(project)
        self.sources = SourceStore(project.path)
        self._paragraphs: ParagraphIndex | None = None
        self._cards: TariffCardIndex | None = None
        self._captures: dict[str, dict[str, Any]] = {}
        self.artifacts = ArtifactService(project)
        self.page_id = str(self.task.get("pageId") or "")
        self.task_id = str(self.task.get("taskId") or "")
        self.snapshot_id = str(
            (self.task.get("plan") or {}).get("inputSnapshotId") or ""
        )
        self.page = self.content.get_page(self.page_id)
        self.snapshot = self.content.read_snapshot(self.snapshot_id)
        self.root = Path(str(project.path) + ".content") / "authoring"
        self.path = self.root / f"{self.task_id}.json"
        self.state = self._load_state()
        # Reach-источники восстанавливаются из state, поэтому корпус
        # строится после загрузки состояния.
        self.source_ids = self._source_ids()
        # Снапшот на старте: капы этапов не плывут внутри одного прогона.
        self._output_stats = self._load_output_stats()
        # Стартовый срез правил отказов: счётчики живые, recall меняется в прогоне.
        self._failure_rules = self._load_failure_rules()
        # Директивы, реально показанные модели на этапе: recall живой, меняется
        # внутри прогона, поэтому провал считается по показанному, а не по старту.
        self._recall_shown: dict[str, set[str]] = {}
        # Смешанный recall при резюме (файлы выросли между смертями задачи)
        # становится наблюдаемым, а не невидимым.
        memory_digest = _digest(_canonical([self._output_stats, self._failure_rules]))
        previous = self.state.get("memoryDigest")
        if previous is not None and previous != memory_digest:
            self._trace("memory", mixed=True, atStart=previous, now=memory_digest)
        self.state["memoryDigest"] = memory_digest

    def _source_ids(self) -> list[str]:
        result = []
        for attempt in self.task.get("attempts") or []:
            source_id = str(
                attempt.get("sourceVersionId")
                or (attempt.get("result") or {}).get("sourceVersionId")
                or ""
            )
            if source_id and source_id not in result:
                result.append(source_id)
        # Попытки reach не попадают в task.attempts: захват пишет SourceStore
        # напрямую, поэтому источник регистрируется в state. Без слияния
        # рестарт восстанавливает корпус без reach-источников и гвард карты
        # отказывает прогону (rX-r2i: registered map evidence address does
        # not resolve).
        for source_id in self.state.get("reachSources") or []:
            if source_id and source_id not in result:
                result.append(source_id)
        return result

    def _load_state(self) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "schemaVersion": 1,
                "taskId": self.task_id,
                "pageId": self.page_id,
                "inputSnapshotId": self.snapshot_id,
                "promptVersion": self.prompt_version,
                "checkpoints": {},
                "assessments": {},
                "evidence": [],
                "outline": None,
                "map": None,
                "briefSha256": None,
                "sections": {},
                "draft": None,
                "selfCheck": None,
                "stageVersions": dict(STAGE_VERSIONS),
            }
        state = _load_json(self.path)
        if state.get("taskId") != self.task_id:
            raise AuthoringError("authoring checkpoint belongs to another task")
        if state.get("inputSnapshotId") != self.snapshot_id:
            raise AuthoringError("authoring checkpoint belongs to another snapshot")
        previous_stages = {
            key: str(value)
            for key, value in (state.get("stageVersions") or {}).items()
            if isinstance(value, str)
        }
        if str(state.get("promptVersion") or "") != self.prompt_version or any(
            previous_stages.get(key) != value
            for key, value in STAGE_VERSIONS.items()
        ):
            # A prompt or stage-contract change must not silently reuse earlier
            # acceptances.  It is also not proof that the reading must be paid
            # again: the decision is made locally before the first paid call
            # (see _ensure_version_compatibility) and nothing is erased here.
            state["versionChange"] = {
                "previousPromptVersion": str(state.get("promptVersion") or ""),
                "promptVersion": self.prompt_version,
                "previousStageVersions": dict(previous_stages),
            }
            state["promptVersion"] = self.prompt_version
        else:
            state.setdefault("stageVersions", dict(STAGE_VERSIONS))
        return state

    def _save(self) -> None:
        try:
            _atomic_json(self.path, self.state)
        except OSError as exc:
            # KA-AUTO-06: ответ уже получен и разобран в self.state, но
            # локальная запись не удалась. Не теряем полученный результат и не
            # повторяем оплачиваемый вызов: отдаём состояние для local_save.
            raise AuthoringSaveFailed(
                f"cannot save authoring checkpoint: {exc}", self.state
            ) from exc
        self._write_run_report()

    def _body(self, source_id: str) -> str:
        path = self.sources.root / source_id / "clean.md"
        try:
            return path.read_bytes().decode("utf-8")
        except OSError as exc:
            raise AuthoringError(f"retained body is unreadable: {source_id}") from exc

    def _output_limit(self, desired: int, stage: str | None = None) -> int:
        """The stage's own ask, capped by the profile ceiling.

        The ask is what the stage needs; the ceiling is what the profile allows.
        Reserving the whole ceiling for a short verdict starves the input budget
        of the whole-article review, so the smaller of the two is the request.
        Этап, уже обрезанный на этом профиле (числовая тень), получает запас
        выше дефолта — тоже не выше потолка; капы двигаются только вверх.
        """
        profile = getattr(self.transport, "profile", None)
        ceiling = getattr(profile, "max_output_tokens", None)
        value = max(1, int(desired))
        if isinstance(ceiling, int) and ceiling > 0:
            value = min(value, ceiling)
            if stage is not None:
                floor = self._output_floor(stage, ceiling)
                if floor > value:
                    # Пол реально поднял кап этого вызова — число в табло.
                    lifts = self.state.setdefault("runMetrics", {}).setdefault(
                        "floorLifts", {}
                    )
                    lifts[stage] = int(lifts.get(stage) or 0) + 1
                value = max(value, floor)
            return value
        return value

    def _load_output_stats(self) -> dict[str, Any]:
        """Сжатая сводка вывода по (профиль, этап); живёт в kap дольше задачи.

        Хранится не поток сэмплов, а ровно то, что нужно полу капа и табло:
        maxOk — максимум out среди НЕобрезанных ответов, truncated — сколько
        раз ответ упёрся в кап, calls — сколько ответов было. Три числа на
        этап вместо массива: файл не растёт с числом прогонов.
        """
        try:
            data = json.loads(
                (self.root / "output-stats.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict) and data.get("version") == OUTPUT_STATS_VERSION:
            profiles = data.get("profiles")
            if isinstance(profiles, dict):
                return {"version": OUTPUT_STATS_VERSION, "profiles": profiles}
        return {"version": OUTPUT_STATS_VERSION, "profiles": {}}

    def _record_output_stat(self, stage: str, out: Any, finish: Any) -> None:
        """Факт этапа в числовую тень; сбой записи не роняет прогон."""
        profile = getattr(self.transport, "profile", None)
        if profile is None or type(out) is not int or out <= 0:
            return
        try:
            digest = profile_digest(profile)
        except Exception:
            return
        summary = (
            self._output_stats.setdefault("profiles", {})
            .setdefault(digest, {})
            .setdefault(stage, {"maxOk": 0, "truncated": 0, "calls": 0})
        )
        summary["calls"] = int(summary.get("calls") or 0) + 1
        if str(finish or "") == "length":
            # Обрезанный out — это кап, в который упёрлись, а не потребность.
            # Успехи ДО обрезки потребность тоже не оценивают (им капа хватало),
            # поэтому maxOk отсчитывается заново с ответов ПОСЛЕ обрезки.
            summary["truncated"] = int(summary.get("truncated") or 0) + 1
            summary["maxOk"] = 0
        else:
            summary["maxOk"] = max(int(summary.get("maxOk") or 0), out)
        try:
            _atomic_json(self.root / "output-stats.json", self._output_stats)
        except Exception:
            pass

    def _bump_metrics(self, stage: str, seconds: float, result: Any) -> None:
        """Табло прогона: только числа, копятся в state на каждом вызове."""
        metrics = self.state.setdefault("runMetrics", {})
        calls = metrics.setdefault("calls", {})
        calls[stage] = int(calls.get(stage) or 0) + 1
        for key, value in (
            ("inTokens", getattr(result, "input_tokens", None)),
            ("outTokens", getattr(result, "output_tokens", None)),
        ):
            if type(value) is int:
                bucket = metrics.setdefault(key, {})
                bucket[stage] = int(bucket.get(stage) or 0) + value
        secs = metrics.setdefault("seconds", {})
        secs[stage] = round(float(secs.get(stage) or 0) + float(seconds or 0), 3)
        if getattr(result, "finish_reason", None) == "length":
            truncated = metrics.setdefault("truncated", {})
            truncated[stage] = int(truncated.get(stage) or 0) + 1

    def _write_run_report(self) -> None:
        """Табло: run-report.json для агрегации по задачам, .md — автопромпт."""
        metrics = self.state.get("runMetrics") or {}
        report = {
            "version": RUN_REPORT_VERSION,
            "taskId": self.task_id,
            "pageId": self.page_id,
            "promptVersion": self.prompt_version,
            "calls": metrics.get("calls") or {},
            "inTokens": metrics.get("inTokens") or {},
            "outTokens": metrics.get("outTokens") or {},
            "seconds": metrics.get("seconds") or {},
            "truncated": metrics.get("truncated") or {},
            "salvage": metrics.get("salvage") or {},
            "density": metrics.get("density") or {},
            "pageType": self.state.get("pageType") or {},
            "water": metrics.get("water") or {},
            "reach": metrics.get("reach") or {},
            "floorLifts": metrics.get("floorLifts") or {},
            "refusals": {
                stage: {
                    code: int((record or {}).get("count") or 0)
                    for code, record in (codes or {}).items()
                    if isinstance(record, dict)
                }
                for stage, codes in (self._failure_rules.get("rules") or {}).items()
            },
        }
        try:
            _atomic_json(self.root / "run-report.json", report)
            (self.root / "run-report.md").write_text(
                _render_run_report(report, (self.state.get("refusalEvents") or [])[-10:]),
                encoding="utf-8",
                newline="\n",
            )
        except Exception:
            pass

    def _output_floor(self, stage: str, ceiling: int | None) -> int:
        """Кап этапа поднимается только после реальной обрезки (finish=length).

        Пол = 4 × самый большой УСПЕШНЫЙ ответ этого этапа: у eco рассуждение
        съедало до 3/4 запаса, четырёхкратный максимум его покрывает. Пол
        считается только по необрезанным out, поэтому опускается сам, когда
        модель перестала обрезаться, а этап без единой обрезки держит дефолт.
        Верхняя граница — потолок профиля; капы двигаются только вверх.
        """
        profile = getattr(self.transport, "profile", None)
        if profile is None:
            return 0
        try:
            summary = (
                self._output_stats.get("profiles", {})
                .get(profile_digest(profile), {})
                .get(stage)
            )
        except Exception:
            return 0
        if not isinstance(summary, dict):
            return 0
        if int(summary.get("truncated") or 0) <= 0:
            return 0
        max_ok = int(summary.get("maxOk") or 0)
        if max_ok <= 0:
            # Этап уже обрезался и ни разу не ответил целиком: пола нет, а
            # дефолт снова обрежется. Единственный честный запас — потолок
            # профиля: иначе прогон падает на первом же вызове.
            return int(ceiling) if isinstance(ceiling, int) and ceiling > 0 else 0
        floor = 4 * max_ok
        if isinstance(ceiling, int) and ceiling > 0:
            return min(floor, ceiling)
        return floor

    def _load_failure_rules(self) -> dict[str, Any]:
        """Счётчики верифицированных отказов по кодам; живут дольше задачи."""
        try:
            data = json.loads(
                (self.root / "failure-rules.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict) and data.get("version") == FAILURE_RULES_VERSION:
            rules = data.get("rules")
            if isinstance(rules, dict):
                # Стартовый срез счётчиков: повтор уже известного на старте кода
                # считается провалом recall и без новой директивы в промпте.
                self._failure_rules_baseline = {
                    stage: {
                        code: int((record or {}).get("count") or 0)
                        for code, record in (codes or {}).items()
                        if isinstance(record, dict)
                    }
                    for stage, codes in rules.items()
                    if isinstance(codes, dict)
                }
                return {"version": FAILURE_RULES_VERSION, "rules": rules}
        self._failure_rules_baseline = {}
        return {"version": FAILURE_RULES_VERSION, "rules": {}}

    def _refusal_event(self, stage: str, reason: str, **fields: Any) -> None:
        """Журнал отказов для разбора: что именно ответила модель (ограничен)."""
        events = self.state.setdefault("refusalEvents", [])
        events.append({"stage": stage, "reason": str(reason)[:300], **fields})
        del events[:-50]

    def _record_failure_rule(self, stage: str, reason: str) -> None:
        """Верифицированный отказ гейта -> счётчик стабильного кода.

        Неклассифицируемый отказ не хранится: без известной директивы recall
        бесполезен. Сбой записи не роняет прогон.
        """
        text = str(reason or "")
        for code, pattern, _directive in REFUSAL_RULE_CODES:
            if pattern not in text:
                continue
            rules = (self._failure_rules.setdefault("rules", {}).setdefault(stage, {}))
            record = rules.setdefault(code, {"count": 0, "afterRecall": 0})
            # Отказ кода, который уже был в снапшоте на старте задачи, — это
            # провал после recall: считаем отдельно (Soft-HURT из Barney).
            known = (self._failure_rules_baseline or {}).get(stage, {}).get(code)
            record["count"] = int(record.get("count") or 0) + 1
            # Новый отказ возвращает код в recall немедленно.
            record["clean"] = 0
            # Провал recall: директива этого кода была в промпте, который модель видела.
            if code in self._recall_shown.get(stage, set()) or (
                type(known) is int and known > 0
            ):
                record["afterRecall"] = int(record.get("afterRecall") or 0) + 1
            try:
                _atomic_json(self.root / "failure-rules.json", self._failure_rules)
            except Exception:
                pass
            return

    def _failure_recall(self, stage: str) -> str:
        """Принудительный recall: директивы кодов, уже отказанных на этапе.

        Правило проверяется пользой, а не живёт вечно: три прохода этапа
        подряд без этого отказа — и код уходит из recall (счётчик обнуляется,
        новое повторение возвращает его сразу).
        """
        rules = (self._failure_rules.get("rules") or {}).get(stage) or {}
        lines = []
        shown: set[str] = set()
        for code, _pattern, directive in REFUSAL_RULE_CODES:
            record = rules.get(code)
            if not isinstance(record, dict) or int(record.get("count") or 0) <= 0:
                continue
            if int(record.get("clean") or 0) >= RECALL_CLEAN_RUNS:
                continue
            shown.add(code)
            note = (
                " (this exact refusal happened before; comply exactly)"
                if int(record.get("afterRecall") or 0) > 0
                else ""
            )
            lines.append(f"- {code}{note}: {directive}.")
        self._recall_shown[stage] = shown
        if not lines:
            return ""
        return (
            "KNOWN REFUSALS OF THIS STAGE (the verifier refuses items like "
            "these; do not produce them):\n" + "\n".join(lines)
        )

    def _stage_passed_clean(self, stage: str) -> None:
        """Этап прошёл без отказов: у известных кодов растёт счётчик clean."""
        changed = False
        for record in (self._failure_rules.get("rules") or {}).get(stage, {}).values():
            if not isinstance(record, dict) or int(record.get("count") or 0) <= 0:
                continue
            if int(record.get("clean") or 0) < RECALL_CLEAN_RUNS:
                record["clean"] = int(record.get("clean") or 0) + 1
                changed = True
        if not changed:
            return
        try:
            _atomic_json(self.root / "failure-rules.json", self._failure_rules)
        except Exception:
            pass

    def _output_ceiling(self) -> int:
        """The most the profile lets one answer spend, or the stage floor."""
        profile = getattr(self.transport, "profile", None)
        ceiling = getattr(profile, "max_output_tokens", None)
        if isinstance(ceiling, int) and ceiling > 0:
            return ceiling
        return 8192

    def _trace(self, stage: str, **fields: Any) -> dict[str, Any]:
        """Keep a bounded, per-call record of wire size, counts and spend."""
        trace = self.state.setdefault("stageTrace", [])
        trace.append({"stage": stage, **fields})
        del trace[:-STAGE_TRACE_LIMIT]
        return trace[-1]

    def _check_control(self) -> None:
        if self.control is not None:
            state = self.control()
            if state in ("pause", "cancel", "stop"):
                raise AuthoringPaused(f"authoring stopped for {state}")

    def _call(
        self,
        stage: str,
        instruction: str,
        user_text: str,
        *,
        max_output_tokens: int = 1200,
        max_input_bytes: int | None = None,
    ) -> dict[str, Any]:
        self._check_control()
        messages = _messages(stage, instruction, user_text)
        profile = getattr(self.transport, "profile", None)
        input_tokens = 0
        counter = getattr(self.transport, "count_input_tokens", None)
        if not callable(counter):
            # A profile-less test adapter may still report only a wire size;
            # a real profile must never send without a token count.
            if profile is not None or not isinstance(self.transport, FakeChatTransport):
                raise AuthoringBlocked(
                    "input token count is unavailable for this model profile"
                )
        else:
            input_tokens = counter(messages, max_output_tokens=max_output_tokens)
            if type(input_tokens) is not int or input_tokens < 0:
                raise AuthoringBlocked(
                    "input token count is invalid for this model profile"
                )
        # Units are kept apart on purpose: bytes size the wire request, tokens
        # bound the window and the reservation.  Mixing them (max(bytes, tokens))
        # charges a text-only estimate against a token budget.
        wire_bytes = len(encode_chat_request(profile, messages, max_output_tokens))
        input_kind = getattr(self.transport, "token_count_kind", "measured")
        if profile is not None and not fits_call(
            profile, input_tokens, max_output_tokens
        ):
            raise AuthoringBlocked(
                f"{stage}: input={input_tokens} ({input_kind}), "
                f"output={max_output_tokens}, bytes={wire_bytes}"
            )
        input_bytes = _input_bytes(messages, profile, max_output_tokens)
        if max_input_bytes is not None and input_bytes > max_input_bytes:
            raise AuthoringBlocked("self-check input exceeds its context bound")
        operation = None
        # The reservation is the window cost: input plus requested output.
        # A byte-only adapter keeps its byte reservation; the two units are
        # never mixed into one number.
        measured = callable(counter)
        reserved = (int(input_tokens) if measured else int(input_bytes)) + int(
            max_output_tokens
        )
        entry = self._trace(
            stage,
            wireBytes=wire_bytes,
            inputUpper=input_tokens,
            inputKind=input_kind if measured else "wire_bytes",
            output=int(max_output_tokens),
            reserved=reserved if self.budget is not None else 0,
        )
        if self.budget is not None:
            operation = self.budget.reserve(stage, reserved)
        try:
            started = time.perf_counter()
            result = self.transport.complete(
                messages, max_output_tokens=max_output_tokens
            )
            entry["seconds"] = round(time.perf_counter() - started, 3)
        except LLMError as exc:
            if operation is not None:
                # ``actual=0`` is honest only when the request provably never
                # left the process (local validation before dispatch).  A
                # dispatched attempt keeps its reservation held and reports
                # usage as unknown: unusable content is not proof that the
                # provider worked for free.  A valid usage block that arrived
                # with the unusable content is kept, not discarded.
                known = getattr(exc, "total_tokens", None)
                if known is not None:
                    self.budget.settle(operation, int(known))
                    entry["actual"] = int(known)
                    entry["held"] = 0
                else:
                    paid = 0 if not exc.dispatched else None
                    self.budget.settle(operation, paid)
                    # A dispatched failure with no usage keeps its reservation.
                    entry["actual"] = paid
                    entry["held"] = None if paid is None else 0
                entry["outcome"] = exc.kind
            raise
        except Exception:
            if operation is not None:
                self.budget.settle(operation, None)
            raise LLMError(
                "LLM delivery is unknown after a transport failure",
                kind="unknown_delivery",
                delivery_uncertain=True,
                dispatched=True,
            ) from None
        if not isinstance(result, ChatResult):
            if operation is not None:
                self.budget.settle(operation, None)
            raise AuthoringError(f"{stage}: transport returned no result")
        entry["actual"] = result.total_tokens
        entry["held"] = None if result.total_tokens is None else 0
        # Фактический выход и причина остановки: без них обрезку не отличить
        # от исчерпанного запаса самого провайдера.
        entry["out"] = result.output_tokens
        entry["finish"] = result.finish_reason
        self._record_output_stat(stage, result.output_tokens, result.finish_reason)
        self._bump_metrics(stage, entry.get("seconds") or 0.0, result)
        if operation is not None:
            # KA-AUTO-06: keep the received answer itself before the risky
            # ledger write.  A failed settle used to leave only the cost, so
            # the same stage had to be paid for again or the answer was lost.
            # A truncated answer is not replayable: it stays a paid failure.
            received = None
            if result.total_tokens is not None and result.finish_reason != "length":
                received = {
                    "taskId": self.task_id,
                    "operationId": str(operation),
                    "stage": stage,
                    "inputDigest": stage_input_digest(self.prompt_version, messages),
                    "text": result.text,
                    "finishReason": result.finish_reason,
                    "actual": int(result.total_tokens),
                }
            recorder = getattr(self.budget, "settle_received", None)
            if received is not None and callable(recorder):
                # Receipt (answer + cost) and ledger in one journal call.
                recorder(operation, result.total_tokens, received)
            else:
                # Record real usage before inspecting the text: valid token
                # accounting is kept even when the content itself is rejected.
                self.budget.settle(operation, result.total_tokens)
        if result.finish_reason == "length":
            raise AuthoringResponseError(f"{stage}: LLM response was truncated")
        # text-quality 4.3: сырой ответ нужен вызывающему — строки RETRIEVE
        # снимает парсер, запросы писателя иначе потеряются.
        self._last_response_text = result.text
        return _json_object(result.text, stage)

    def reader_intent(self) -> dict[str, Any]:
        """Fix the reader's question from page and semantic rows before reading sources."""
        rows = self.snapshot.get("rows") or []
        numbers: list[dict[str, int]] = []
        seen_ids: set[int] = set()
        for number, row in enumerate(rows, start=1):
            row_id = row.get("rowId")
            if type(row_id) is not int or row_id in seen_ids:
                raise AuthoringBlocked("snapshot has invalid or duplicate row IDs")
            seen_ids.add(row_id)
            numbers.append({"number": number, "rowId": row_id})
        neighbours = _neighbour_pages(
            self.content.list_pages().get("pages") or [], self.page
        )
        binding = _digest(
            _canonical(
                [self.snapshot_id, self.prompt_version, self.page, rows, neighbours]
            )
        )
        previous = self.state.get("readerIntent") or {}
        if previous.get("inputDigest") == binding:
            return previous
        rows_text = (
            "PAGE:\n"
            + _canonical(self.page)
            + "\nQUERY ROWS (local number: verbatim phrase):\n"
            + "\n".join(
                f"{item['number']}: {_row_phrase(rows[item['number'] - 1])}"
                for item in numbers
            )
            + "\nEXISTING NEIGHBOURING PAGES:\n"
            + _canonical(neighbours)
        )
        instruction = (
            "Using the page, its numbered query rows and confirmed neighbouring "
            "pages of the same site and language, identify the reader's question, "
            "intended action and topic boundary. Return "
            '{"question":"...","action":"...","boundary":"...",'
            '"examples":[{"number":1,"decision":"include|exclude",'
            '"reason":"...","neighborPageId":"optional existing page ID"}]}'
            ". Examples use the SAME local numbers shown above; the program maps "
            "them back to the snapshot rows. A number is a verbatim phrase of the "
            "frozen snapshot; pageId names a registered page, never a result group. "
            "Do not invent neighbouring pages or claim that a product belongs to "
            "only one page. An exclusion without a neighbouring page needs a "
            "reason. Answer small: at most THREE examples and no commentary."
        )
        try:
            payload = self._call(
                "reader_intent",
                instruction,
                rows_text,
                max_output_tokens=self._output_limit(4000, "reader_intent"),
            )
        except AuthoringResponseError as exc:
            if "truncated" not in str(exc):
                raise
            # The full map can overrun the answer budget.  One compact retry
            # asks for the mandatory boundary only, so the run continues.
            payload = self._call(
                "reader_intent",
                "Return only the article boundary: question, action, boundary "
                "and at most three examples with local numbers and reasons. "
                "No groups this time.",
                rows_text,
                max_output_tokens=self._output_limit(3000, "reader_intent"),
            )
        for key in ("question", "action", "boundary"):
            if not isinstance(payload.get(key), str) or not payload[key].strip():
                raise AuthoringResponseError(f"reader_intent: missing {key}")
        examples = payload.get("examples")
        if not isinstance(examples, list) or (rows and not examples):
            raise AuthoringResponseError("reader_intent: examples are missing")
        by_number = {item["number"]: item["rowId"] for item in numbers}
        row_ids = {row.get("rowId") for row in rows}
        neighbour_ids = {page.get("pageId") for page in neighbours}
        kept: list[dict[str, Any]] = []
        for item in examples:
            try:
                kept.append(
                    self._intent_example(item, by_number, row_ids, neighbour_ids)
                )
            except AuthoringResponseError as exc:
                # Пример служебный, а вопрос, действие и граница уже получены:
                # одна негодная строка не стоит всего прогона (r5-mem5: первая
                # попытка умерла здесь и была начата заново вручную).
                self._refusal_event(
                    "reader_intent", str(exc), example=str(item)[:200]
                )
        if rows and not kept:
            raise AuthoringResponseError("reader_intent: examples are missing")
        intent = {**payload, "examples": kept}
        if payload.get("groups") is not None:
            intent["groups"] = _intent_groups(
                payload["groups"],
                {item["number"]: item["rowId"] for item in numbers},
            )
        intent["rowNumbers"] = numbers
        intent["inputDigest"] = binding
        self.state["readerIntent"] = intent
        self._save()
        return intent

    @staticmethod
    def _intent_example(
        item: Any, by_number: dict[int, str], row_ids: set, neighbour_ids: set
    ) -> dict[str, Any]:
        """One example of the reader intent, its local number mapped to the row."""
        # The model only ever sees local numbers; the raw snapshot id is
        # restored here, so a correct answer is never judged "unknown row".
        if isinstance(item, dict) and "number" in item and "rowId" not in item:
            number = item.get("number")
            if type(number) is not int or number not in by_number:
                raise AuthoringResponseError("reader_intent: example has an unknown number")
            item["rowId"] = by_number[number]
        if not isinstance(item, dict) or item.get("rowId") not in row_ids:
            raise AuthoringResponseError("reader_intent: example has an unknown row")
        if item.get("decision") not in ("include", "exclude") or not str(
            item.get("reason") or ""
        ).strip():
            raise AuthoringResponseError("reader_intent: invalid example decision")
        if item.get("neighborPageId") and item["neighborPageId"] not in neighbour_ids:
            raise AuthoringResponseError("reader_intent: unknown neighbouring page")
        return item

    def _source_meta(self, source_id: str) -> dict[str, Any]:
        try:
            return self.sources.get_meta(source_id)
        except SourceError as exc:
            raise AuthoringError(f"source version is missing: {source_id}") from exc

    def _store_checkpoint(
        self,
        source_id: str,
        body_digest: str,
        accepted: Mapping[int, dict[str, Any]],
        chunk_assessments: Mapping[int, dict[str, Any]],
        total: int,
        packing: str = "legacy",
    ) -> None:
        ordered = [accepted[index] for index in sorted(accepted)]
        items = [
            {"index": index, **chunk_assessments[index]}
            for index in sorted(chunk_assessments)
        ]
        aggregate = _aggregate_assessment(chunk_assessments)
        self.state["checkpoints"][source_id] = {
            "sourceVersionId": source_id,
            "bodySha256": body_digest,
            "promptVersion": self.prompt_version,
            "packingVersion": packing,
            "readerIntentDigest": _digest(
                _canonical(self.state.get("readerIntent") or {})
            ),
            "chunks": ordered,
            "complete": (
                len(ordered) == total
                and total > 0
                and all(item.get("accepted") is True for item in ordered)
            ),
        }
        self.state["assessments"][source_id] = {
            "sourceVersionId": source_id,
            "chunks": items,
            "aggregate": aggregate,
        }

    def _base_evidence_digest(self) -> str:
        """Digest of the reading registry only, with its bound body versions.

        Y additions must not look like a changed basis: a registered candidate
        is appended, while a re-read or replaced body really does invalidate an
        accepted plan and its selections.
        """
        base = [
            item
            for item in self.state.get("evidence") or []
            if not _selection_evidence(item)
        ]
        bodies = [
            [
                source_id,
                (self.state.get("checkpoints", {}).get(source_id) or {}).get(
                    "bodySha256"
                ),
            ]
            for source_id in self.source_ids
        ]
        digest = _digest(_canonical([base, bodies]))
        self.state["evidenceBaseDigest"] = digest
        return digest

    def _plan_binding(self) -> str:
        """One binding for the plan, its rows, boundary and reading basis."""
        return _digest(
            _canonical(
                [
                    self.snapshot_id,
                    self.prompt_version,
                    self.page,
                    self.snapshot.get("rows") or [],
                    self._base_evidence_digest(),
                    self.state.get("readerIntent") or {},
                ]
            )
        )

    def _store_overview_plan(self, plan: Any) -> None:
        """Validate the plan the overview proposed; a bad one is redone once.

        The reading answer is already paid for, so an unusable plan is recorded
        and replaced by one comparative outline instead of failing the pass.
        """
        if plan is None:
            return
        if not isinstance(plan, dict):
            # The reading answer is already paid for; an unusable plan shape
            # must not discard it before the checkpoint is written.
            self.state["overviewPlanRejected"] = (
                "reading_overview: plan must be an object"
            )
            return
        candidate = dict(plan)
        try:
            sections = candidate.get("sections")
            if (
                isinstance(sections, list)
                and sections
                and candidate.get("writeOrder") is None
            ):
                candidate["writeOrder"] = [
                    str(item.get("sectionId"))
                    for item in sections
                    if isinstance(item, dict)
                ]
            self._normalize_plan_sections(candidate)
            self._validate_outline_structure(candidate)
        except AuthoringError as exc:
            # A rejected plan (including a missing reader question) is a local
            # refusal: the paid reading stays and one comparative plan follows.
            self.state["overviewPlanRejected"] = str(exc)
            return
        self.state["overviewPlan"] = {
            "inputDigest": self._plan_binding(),
            "payload": candidate,
            "source": "overview",
        }

    def _normalize_plan_sections(self, payload: dict[str, Any]) -> None:
        """Give every section its reader question and list fields.

        The same normalization runs for an overview plan and a separate
        outline, so both paths store one shape: the reader question, the
        products and tariffs the answer needs, and the conditions that must
        survive into the brief.
        """
        for section in payload.get("sections") or []:
            if not isinstance(section, dict):
                continue
            question = str(
                section.get("question") or section.get("intent") or ""
            ).strip()
            section["question"] = question
            for field in ("products", "conditions"):
                value = section.get(field)
                if value is None:
                    section[field] = []
                    continue
                if not isinstance(value, list) or any(
                    not isinstance(item, str) or not item.strip() for item in value
                ):
                    raise AuthoringError(f"outline section has invalid {field}")
                section[field] = [item.strip() for item in value]
            tariff = section.get("tariff")
            if tariff is not None and not isinstance(tariff, str):
                raise AuthoringError("outline section has an invalid tariff")
        # Auto mode cannot answer without a question per section.
        if (self.task.get("plan") or {}).get("executionMode") == "auto":
            for section in payload.get("sections") or []:
                if isinstance(section, dict) and not section.get("question"):
                    raise AuthoringError("outline section has no reader question")
        # The program, not the model, fills a missing product from what the
        # reading actually found; when nothing was found the gap is recorded so
        # the section still runs on a text search instead of stopping the pass.
        known = self._known_products()
        for section in payload.get("sections") or []:
            if not isinstance(section, dict):
                continue
            if str(section.get("product") or "").strip():
                continue
            text = " ".join(
                str(section.get(key) or "") for key in ("heading", "intent", "question")
            ).casefold()
            found = next((name for name in known if name.casefold() in text), "")
            if found:
                section["product"] = found
            elif self._is_tariff_section(section):
                section["productGap"] = (
                    "no product named by the plan and none matched the source maps"
                )
            if self._is_tariff_section(section) and not (
                str(section.get("tariff") or "").strip()
                or section.get("conditions")
                or str(section.get("tariffGap") or "").strip()
                or str(section.get("conditionsGap") or "").strip()
            ):
                section["conditionsGap"] = (
                    "the plan states no plan name or condition for this section"
                )

    def _known_products(self) -> list[str]:
        """Products the reading actually named, most mentioned first."""
        counts: dict[str, int] = {}
        for item in (self.state.get("sourceMaps") or {}).values():
            for name in item.get("entities") or []:
                if isinstance(name, str) and name.strip():
                    key = name.strip()
                    counts[key] = counts.get(key, 0) + 1
        return [
            name for name, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ][:CORPUS_PRODUCTS]

    def _overview_plan(self, plan_binding: str) -> dict[str, Any] | None:
        """Reuse the overview plan only while it is complete and still bound."""
        candidate = self.state.get("overviewPlan") or {}
        if candidate.get("inputDigest") != plan_binding:
            return None
        payload = dict(candidate.get("payload") or {})
        try:
            self._validate_outline_structure(payload)
        except AuthoringError as exc:
            self.state["overviewPlanRejected"] = str(exc)
            self.state["overviewPlan"] = None
            return None
        return payload

    def _merge_source_map(
        self, source_id: str, incoming: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Accumulate one chunk's map into its source's map."""
        maps = self.state.setdefault("sourceMaps", {})
        current = maps.get(source_id) or self._empty_source_map(source_id)
        for key in ("entities", "conditions", "divergences", "gaps"):
            values = list(current.get(key) or [])
            for item in incoming.get(key) or []:
                if item not in values:
                    values.append(item)
            current[key] = values
        described = str(incoming.get("role") or "").strip()
        if described:
            current["describedRole"] = described
        maps[source_id] = current
        return current

    def _empty_source_map(self, source_id: str) -> dict[str, Any]:
        meta = self._source_meta(source_id)
        role, publisher = _source_identity(meta, self._source_products(source_id))
        return {
            "sourceVersionId": source_id,
            "role": role,
            "publisher": publisher or None,
            "capturedAt": meta.get("capturedAt"),
            "entities": [],
            "conditions": [],
            "divergences": [],
            "gaps": [],
        }

    def _source_maps_text(self) -> str:
        """Every source map in source order, for one comparative plan."""
        maps = self.state.setdefault("sourceMaps", {})
        for source_id in self.source_ids:
            if source_id not in maps:
                maps[source_id] = self._empty_source_map(source_id)
        return _canonical([maps[source_id] for source_id in self.source_ids])

    def _paragraph_list(self, source_id: str, start: int, end: int) -> str:
        """Addresses of the paragraphs this chunk contains, without their text.

        The chunk body itself stays unchanged; ids, offsets and the heading
        chain travel next to it so a citation has a stable address.
        """
        try:
            paragraphs = self._paragraph_index().within(source_id, start, end)
        except KeyError:
            return "no paragraph index for this source"
        return "\n".join(
            f"p{item['paragraphId']} [{item['start']},{item['end']}) "
            f"{' > '.join(item['headingPath']) or 'no heading'}"
            for item in paragraphs
        )


    # --- идентичность проверок -------------------------------------------

    def _project_key(self) -> str:
        return str(self.content.read_registry().get("projectId") or "")


    def _terminal_block_fingerprint(self, view: dict[str, Any]) -> str | None:
        checks = self.state.get("selfCheck") or {}
        latest = view.get("latest") or {}
        kinds = ("map", "brief", "draft", "self_check")
        versions = [latest.get(kind) for kind in kinds]
        if (
            checks.get("result") != "blocked"
            or checks.get("repairable")
            or any(not isinstance(item, dict) for item in versions)
            or versions[-1].get("result") != "blocked"
        ):
            return None
        artifact_ids = [item["artifactVersionId"] for item in versions[:3]]
        if set(checks.get("artifactVersionIds") or []) != set(artifact_ids) or set(
            versions[-1].get("artifactVersionIds") or []
        ) != set(artifact_ids):
            return None
        filenames = {
            "map": "map.json",
            "brief": "brief.md",
            "draft": "draft.md",
            "self_check": "self-check.json",
        }
        contents = []
        for kind, item in zip(kinds, versions):
            if item.get("file") != filenames[kind]:
                raise AuthoringBlocked(
                    "registered artifact receipt has an invalid filename"
                )
            path = self.artifacts._version_dir(item) / filenames[kind]
            try:
                raw = path.read_bytes()
            except OSError as exc:
                raise AuthoringBlocked(
                    "registered artifact for blocked review is unreadable"
                ) from exc
            if hashlib.sha256(raw).hexdigest() != item.get("contentDigest"):
                raise AuthoringBlocked(
                    "registered artifact for blocked review has changed"
                )
            contents.append(raw)
        try:
            registered_check = json.loads(contents[-1])
        except (UnicodeDecodeError, ValueError) as exc:
            raise AuthoringBlocked("registered blocked review is invalid") from exc
        if registered_check != checks:
            return None
        sources = [
            [sid, _digest(self._ready_body(sid)), self._source_meta(sid)]
            for sid in self.source_ids
        ]
        registry = self.content.read_registry()
        return _digest(
            _canonical(
                [
                    registry.get("projectId"),
                    self.page_id,
                    self.task_id,
                    self.snapshot_id,
                    self.prompt_version,
                    REVIEW_RULE_VERSION,
                    self._review_profile_binding(),
                    self.page,
                    self.snapshot,
                    {
                        key: (self.task.get("plan") or {}).get(key)
                        for key in (
                            "inputSnapshotId",
                            "engine",
                            "depth",
                            "referencesRequested",
                            "selectedUrls",
                            "commissionDraft",
                            "commissionReason",
                            "executionMode",
                            "llmProfileDigest",
                            "maxTotalTokens",
                        )
                    },
                    sources,
                    [item["artifactVersionId"] for item in versions],
                    self.state.get("readerIntent"),
                    self.state.get("evidence"),
                    self.state.get("sections"),
                    self.state.get("draft"),
                    checks,
                ]
            )
        )

    def _partial_draft(self) -> str:
        """The text that exists when a section refuses to be written."""
        outline = self.state.get("outline") or {}
        sections = outline.get("sections") or []
        records = self.state.get("sections") or {}
        # П3: a refused section must not cost the ones already written, so the
        # body keeps every section that has text instead of demanding all.
        body = render_parts(
            [
                section
                for section in sections
                if isinstance(records.get(section.get("sectionId")), dict)
                and str(records[section["sectionId"]].get("text") or "").strip()
            ],
            records,
        )
        if not body.strip():
            return ""
        heading = str(outline.get("h1") or self.page.get("workingTitle") or "Draft")
        return f"# {heading}\n\n{body}\n"

    def _blocked_checks(self, artifact_ids: list[str], reason: str) -> dict[str, Any]:
        """A refusal that still ships the text: the draft stays registered."""
        return {
            "schemaVersion": 1,
            "pageId": self.page_id,
            "inputSnapshotId": self.snapshot_id,
            "taskId": self.task_id,
            "result": "blocked",
            "note": "blocked before the paid review: " + reason,
            "issues": [reason],
            "findings": [],
            "defects": [],
            "repairable": False,
            "artifactVersionIds": list(artifact_ids),
            "phases": 0,
            "independent": False,
        }

    def _repair_loop(
        self,
        binding: Mapping[str, Any],
        artifact_ids: list[str],
        checks: dict[str, Any],
        draft_result: dict[str, Any] | None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any], list[str]]:
        """Two paid repair rounds at most; the last draft keeps its manifest."""
        rounds = 0
        while (
            self.task.get("goal") == "draft"
            and checks.get("repairable")
            and rounds < MAX_REPAIR_ROUNDS
        ):
            section_ids = {
                item["sectionId"] for item in self.state["outline"]["sections"]
            }
            try:
                groups = repair_groups(
                    {"result": checks["result"], "issues": checks.get("findings")},
                    section_ids,
                )
            except AuthoringError as exc:
                # Nothing repairable was described: stop here instead of
                # spending another round on the same unchanged findings.
                checks["issues"].append(str(exc))
                checks["repairable"] = False
                self.state["selfCheck"] = checks
                self._save()
                break
            # Count a round only when a repair is actually attempted.
            rounds += 1
            try:
                draft = self._repair_draft(groups, artifact_ids)
            except AuthoringBlocked as exc:
                checks["issues"].append(str(exc))
                checks["repairable"] = False
                self.state["selfCheck"] = checks
                self._save()
            except (AuthoringPaused, AuthoringSaveFailed, AuthoringResponseError):
                raise
            except AuthoringError as exc:
                checks["issues"].append(str(exc))
                checks["repairable"] = False
                self.state["selfCheck"] = checks
                self._save()
            else:
                draft_result = self.artifacts.register(
                    self.page_id,
                    "draft",
                    "draft.md",
                    draft,
                    input_snapshot_id=self.snapshot_id,
                    task_id=self.task_id,
                    commission=str(
                        (self.task.get("plan") or {}).get("commissionReason")
                        or "draft commissioned in confirmed plan"
                    ),
                )
                artifact_ids = [
                    str(binding["mapVersionId"]),
                    str(binding["briefVersionId"]),
                    draft_result["artifact"]["artifactVersionId"],
                ]
                self.state.pop("pendingRepairs", None)
                self.state["selfCheck"] = None
                checks = self.self_check(artifact_ids)
                # Секции, чья правка не применилась, названы честно: их находка
                # пережила попытку, а не осталась без ремонта.
                failed = dict((self.state.get("repairAttempt") or {}).get("failed") or {})
                checks["issues"].extend(failed.values())
                if not checks.get("repairable"):
                    # Another look cannot help unless the review says the
                    # remaining defects are addressable.
                    self.state["selfCheck"] = checks
                    self._save()
        if rounds >= MAX_REPAIR_ROUNDS and checks.get("repairable"):
            # The defect survived the allowed rounds: keep the text and say so.
            checks["repairable"] = False
            checks["issues"].append(
                "repair rounds exhausted; the registered draft keeps its defect manifest"
            )
            self.state["selfCheck"] = checks
            self._save()
        return draft_result, checks, artifact_ids

    def run(self) -> dict[str, Any]:
        """Produce and register map/brief/(draft)/self-check.

        Табло пишется при любом выходе: умерший прогон — самый интересный
        для разбора случай, и он не должен уходить без чисел.
        """
        try:
            return self._run()
        finally:
            self._write_run_report()

    def _run(self) -> dict[str, Any]:
        self._ensure_version_compatibility()
        if self.task.get("goal") == "draft" and not (self.task.get("plan") or {}).get(
            "commissionDraft"
        ):
            raise AuthoringError("draft was not commissioned")
        self._check_control()
        self._drop_repeated_headings()
        terminal = self.state.get("terminalReview") or {}
        if terminal:
            view = self.artifacts.read_page(
                self.page_id, input_snapshot_id=self.snapshot_id, task_id=self.task_id
            )
            current_draft = (view.get("latest") or {}).get("draft") or {}
            if (
                terminal.get("draftVersionId")
                and current_draft.get("artifactVersionId") != terminal["draftVersionId"]
            ):
                raise AuthoringBlocked(
                    "registered draft changed; reopen its sections before review"
                )
            fingerprint = self._terminal_block_fingerprint(view)
            if fingerprint and terminal.get("inputDigest") == fingerprint:
                latest = view["latest"]
                return {
                    "map": latest["map"],
                    "brief": latest["brief"],
                    "draft": latest["draft"],
                    "selfCheck": latest["self_check"],
                    "task": self.task,
                    "checks": self.state["selfCheck"],
                }
        if (self.task.get("plan") or {}).get("executionMode") == "auto":
            self.reader_intent()
        try:
            self.read_all()
        except AuthoringBlocked as exc:
            # Reading cannot complete: the run records the limitation and a
            # blocked self-check beside the saved map (П3) instead of ending
            # with nothing after the paid reading attempts.
            reading_block = str(exc)
            if not (self.state.get("checkpoints") or {}):
                raise
            self.state["readingIncomplete"] = reading_block
            self._save()
            # No text exists yet, so the check carries no artifact versions:
            # export refuses it until the reading is completed and a real
            # draft is registered.
            checks = self._blocked_checks([], reading_block)
            self.state["selfCheck"] = checks
            self._save()
            raise AuthoringBlocked(reading_block) from exc
        # QA17: bind every downstream step to one consistent set of current
        # input versions.  A supported edit to the registered brief or map is
        # the authoritative input; the internal map/brief are generated and
        # registered only when nothing is registered yet.  This keeps sections,
        # the self-check, the artifact ids and the receipts on one binding
        # instead of overwriting an edit and then failing the version check.
        if self._registered_brief_view() is None:
            # text-quality 3.2: голодный план добирает факты до брифа.
            # Новые вызовы только здесь: в базовом сценарии поиск пуст.
            if (self.task.get("plan") or {}).get("executionMode") == "auto":
                self.reach(self.outline())
                if int(
                    ((self.state.get("runMetrics") or {}).get("reach") or {}).get(
                        "pages"
                    )
                    or 0
                ):
                    # План строится заново уже с новым корпусом. Группы строк
                    # привязаны к секциям плана: со старыми секциями они
                    # несовместимы, и диспозиция спросит строки заново.
                    for key in (
                        "outline",
                        "map",
                        "rowUnits",
                        "rowDispositions",
                        "rowDispositionsBinding",
                    ):
                        self.state.pop(key, None)
                    self._save()
            map_payload, brief_text = self.brief()
            self.artifacts.register(
                self.page_id,
                "map",
                "map.json",
                json.dumps(map_payload, ensure_ascii=False, indent=2, sort_keys=True),
                input_snapshot_id=self.snapshot_id,
                task_id=self.task_id,
            )
            self.artifacts.register(
                self.page_id,
                "brief",
                "brief.md",
                brief_text,
                input_snapshot_id=self.snapshot_id,
                task_id=self.task_id,
            )
        binding = self._registered_brief_view()
        if binding is None:
            raise AuthoringError("registered brief/map binding is missing")
        # Adopt the registered versions as the pipeline input so sections use
        # the corrected map (H1/sections/exclusions) and the corrected brief.
        if isinstance(binding.get("map"), dict):
            self.state["map"] = binding["map"]
            # QA17: the current map is the single structure source.  A corrected
            # registered map must displace the stale cached outline, otherwise
            # sections()/the deterministic check keep writing the old H1 and
            # headings under a receipt that names the new map.
            if isinstance(binding["map"].get("sections"), list):
                self.state["outline"] = binding["map"]
        self.state["briefText"] = str(binding["text"])
        if (self.task.get("plan") or {}).get("executionMode") == "auto":
            self._validated_map_evidence()
        artifact_ids = [
            str(binding["mapVersionId"]),
            str(binding["briefVersionId"]),
        ]
        draft_result = None
        blocked_reason = ""
        if self.task.get("goal") == "draft":
            draft: str | None = None
            try:
                draft = self.sections()
            except AuthoringBlocked as exc:
                # П3: even a refused section ships what was written, with the
                # reason recorded beside it, instead of nothing at all.
                blocked_reason = str(exc)
                draft = self._partial_draft()
            # An empty body is not a draft: the refusal ships the map, the brief
            # and its reason instead of an empty file pretending to be text.
            if not draft.strip() or not draft.split("\n\n", 1)[-1].strip():
                draft = ""
            if not draft:
                draft_result = None
            else:
                # The registered text is the draft this run stands behind, so
                # the deterministic checks read it and not a missing record.
                self.state["draft"] = draft
                draft_result = self.artifacts.register(
                    self.page_id,
                    "draft",
                    "draft.md",
                    draft,
                    input_snapshot_id=self.snapshot_id,
                    task_id=self.task_id,
                    commission=str(
                        (self.task.get("plan") or {}).get("commissionReason")
                        or "draft commissioned in confirmed plan"
                    ),
                )
                artifact_ids.append(draft_result["artifact"]["artifactVersionId"])
        # sections() regenerates the internal brief; the registered versions
        # remain the authoritative input for the self-check context.
        if isinstance(binding.get("map"), dict):
            self.state["map"] = binding["map"]
        self.state["briefText"] = str(binding["text"])
        if blocked_reason:
            checks = self._blocked_checks(artifact_ids, blocked_reason)
            self.state["selfCheck"] = checks
            self._save()
        try:
            checks = self.self_check(artifact_ids)
        except AuthoringBlocked as exc:
            # A known blocking error stops the expensive review, but the task
            # still ends with its draft and a receipt (П3).
            checks = self._blocked_checks(artifact_ids, str(exc))
            self.state["selfCheck"] = checks
            self._save()
        if blocked_reason:
            # П3: the refusal that cost a section is recorded beside the review
            # of what was written instead of vanishing with the draft.
            checks.setdefault("issues", []).append(blocked_reason)
            self.state["selfCheck"] = checks
            self._save()
        attempt = self.state.get("repairAttempt") or {}
        if (
            self.task.get("goal") == "draft"
            and checks.get("repairable")
            and attempt.get("inputArtifactIds") == artifact_ids[:2]
            and attempt.get("beforeDigest")
            == _digest(str(self.state.get("draft") or ""))
        ):
            checks["repairable"] = False
            checks["issues"].append("automatic repair already attempted for this draft")
            self.state["selfCheck"] = checks
            self._save()
        # П4: the repair loop has a hard ceiling; after it the best version is
        # registered with a defect manifest instead of another paid round.
        draft_result, checks, artifact_ids = self._repair_loop(
            binding, artifact_ids, checks, draft_result
        )
        self._check_control()
        check_result = self.artifacts.register(
            self.page_id,
            "self_check",
            "self-check.json",
            json.dumps(checks, ensure_ascii=False, indent=2, sort_keys=True),
            input_snapshot_id=self.snapshot_id,
            task_id=self.task_id,
        )
        if (
            self.task.get("goal") == "draft"
            and checks.get("result") == "blocked"
            and not checks.get("repairable")
        ):
            fingerprint = self._terminal_block_fingerprint(check_result["page"])
            if fingerprint:
                self.state["terminalReview"] = {
                    "inputDigest": fingerprint,
                    "draftVersionId": artifact_ids[-1],
                }
                self._save()
        return {
            "map": binding.get("mapMeta"),
            "brief": binding.get("briefMeta"),
            "draft": draft_result["artifact"] if draft_result else None,
            "selfCheck": check_result["artifact"],
            "task": check_result.get("task"),
            "checks": checks,
        }


