"""Command line interface for keyassort-oss (entry point ``ka``).

The CLI is a thin layer over :class:`keyassort.kap.KapProject`: argument
parsing, human readable rendering and exit codes.  All database work happens
in the library.

Exit codes:
    0  success
    1  operation failed (bad group id, validation problems, I/O error)
    2  usage error or missing dependency (for example the web UI)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import __version__, crypto, formats, languages
from .cleaning import CleaningTools
from .clustering import DEFAULT_ENGINE, ClusterEngine, apply_clusters
from .collect import CollectionSettings, CollectionWriter, XmlRiverCollector
from .content import ContentError, ContentService
from .content_artifacts import ArtifactService
from .content_export import ExportService
from .content_sources import SourceStore
from .content_tasks import TaskService
from .db import CLUSTER_TAB, RESULT_TAB, KapError
from .kap import KapProject
from .models import Group
from .niche import NicheAnalysis
from .positions import PositionColumn, PositionStore
from .serp import SerpRepository

__all__ = ["build_parser", "main"]

_TAB_CHOICES = (RESULT_TAB, CLUSTER_TAB)


# ----------------------------------------------------------------------
# rendering helpers
# ----------------------------------------------------------------------
def _print_json(payload: Any) -> None:
    json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


def _render_group_tree(groups: Iterable[Group], depth_limit: int | None = None) -> None:
    def walk(nodes: Sequence[Group], level: int) -> None:
        for node in nodes:
            indent = "  " * level
            print(
                f"{indent}{node.name}  [id={node.id} phrases={node.phrase_count} "
                f"total={node.total_phrase_count} sort={node.sort_order}]"
            )
            if depth_limit is None or level + 1 < depth_limit:
                walk(node.children, level + 1)

    walk(list(groups), 0)


def _render_groups(groups: Sequence[Group]) -> None:
    if not groups:
        print("no groups")
        return
    print(f"{'id':>8}  {'parent':>8}  {'sort':>4}  {'phrases':>7}  {'total':>7}  name")
    for group in groups:
        print(
            f"{group.id:>8}  {group.parent_id:>8}  {group.sort_order:>4}  "
            f"{group.phrase_count:>7}  {group.total_phrase_count:>7}  {group.path or group.name}"
        )


def _render_phrases(phrases: Sequence[Any]) -> None:
    if not phrases:
        print("no phrases")
        return
    print(f"{'row_id':>8}  {'group':>8}  {'lang':>4}  {'volume':>10}  text")
    for phrase in phrases:
        volume = "" if phrase.volume is None else f"{phrase.volume:g}"
        print(
            f"{phrase.row_id:>8}  {phrase.group_id:>8}  {(phrase.language or ''):>4}  "
            f"{volume:>10}  {phrase.text}"
        )


def _confirm(question: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        return True
    answer = input(f"{question} [y/N] ").strip().lower()
    return answer in ("y", "yes", "д", "да")


def _confirm_clear(question: str) -> bool:
    """Очистку разрешает только точный «Да».

    Оракул: ``Import.CheckToClearLeftTab`` — bool из диалога
    «Да (очистить вкладку) / Нет (добавить) / Отмена»
    (docs/dotnet-dump.txt:35179, FALSIFICATION.md:168). Иной ввод и
    не-интерактивный stdin — отказ, данные не трогаем.
    """
    if not sys.stdin.isatty():
        return False
    return input(f"{question} (введите «Да»): ") == "Да"


def _open(args: argparse.Namespace, readonly: bool | None = None) -> KapProject:
    mode = bool(getattr(args, "readonly", False)) if readonly is None else readonly
    return KapProject(args.project, readonly=mode)


def _resolve_phrase_id(
    project: KapProject, text: str, group_id: int | None = None
) -> int | None:
    """Return the master phrase id for ``text``, optionally adding it to a group."""
    conn = project.connection
    if group_id is not None:
        encrypted = crypto.encrypt(text)
        row = conn.execute(
            "SELECT PhraseID FROM ResTable WHERE parentID = ? AND isGroup = 0 "
            "AND Phrase = ? LIMIT 1",
            (int(group_id), encrypted),
        ).fetchone()
        if row is not None:
            return int(row[0])
        row_id = project.add_phrase(int(group_id), text)
        row = conn.execute(
            "SELECT PhraseID FROM ResTable WHERE id = ?", (row_id,)
        ).fetchone()
        return int(row[0]) if row is not None else None
    for phrase in project.search_phrases(text, limit=20):
        if phrase.text == text:
            return phrase.phrase_id
    # Projects without a built FTS index still have the encrypted master row.
    row = conn.execute(
        "SELECT Id FROM Phrases WHERE Phrase = ? LIMIT 1", (crypto.encrypt(text),)
    ).fetchone()
    return int(row[0]) if row is not None else None


# ----------------------------------------------------------------------
# commands
# ----------------------------------------------------------------------
def cmd_new(args: argparse.Namespace) -> int:
    """Create a vendor-compatible empty project."""
    KapProject.create(args.project, overwrite=bool(args.force)).close()
    print(f"created: {args.project}")
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        info = project.info()
        stats = project.stats()
        if args.json:
            payload = info.to_dict()
            payload["stats"] = stats
            _print_json(payload)
            return 0
        print(f"project:   {info.path}")
        print(f"size:      {info.size_bytes / 1024 / 1024:.2f} MiB")
        print(f"modified:  {info.modified}")
        print(f"version:   {info.version or '-'}")
        print(f"readonly:  {info.readonly}")
        print(
            f"groups:    {stats['groups']} (top level: {stats['top_level_groups']}, "
            f"max depth: {stats['max_depth']}, empty: {stats['empty_groups']})"
        )
        print(
            f"phrases:   {stats['phrases']} in the results tree, {stats['phrases_table']} in Phrases"
        )
        print(
            f"clusters:  {stats['clusters']} ({stats['clustered_phrases']} clustered phrases, "
            f"{stats['unclustered_phrases']} in the not-grouped bucket)"
        )
        print(f"urls:      {stats['urls']}")
        if stats["languages"]:
            langs = ", ".join(
                f"{code}={count}" for code, count in stats["languages"].items()
            )
            print(f"languages: {langs}")
        for tab in info.tabs:
            print(f"tab {tab['id']}: {tab['name']} (type {tab['type']})")
    return 0


def cmd_tree(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        groups = project.tree(tab=args.tab)
        if args.json:
            _print_json([group.to_dict() for group in groups])
            return 0
        if not groups:
            print("no groups")
            return 0
        _render_group_tree(groups, depth_limit=args.depth)
    return 0


def cmd_groups(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        groups = project.groups(
            parent_id=args.parent, tab=args.tab, language=args.language
        )
        if args.json:
            _print_json([group.to_dict(include_children=False) for group in groups])
            return 0
        _render_groups(groups)
    return 0


def cmd_phrases(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        phrases = project.phrases(
            group_id=args.group,
            search=args.search,
            limit=args.limit,
            offset=args.offset,
            language=args.language,
            recursive=args.recursive,
            tab=args.tab,
        )
        if args.json:
            _print_json([phrase.to_dict() for phrase in phrases])
            return 0
        _render_phrases(phrases)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        destination = Path(args.output)
        if args.format == "xlsx":
            count = project.export_xlsx(
                destination, args.group, recursive=not args.no_recursive
            )
        else:
            count = project.export_csv(
                destination, args.group, recursive=not args.no_recursive
            )
        print(f"exported {count} phrase(s) to {destination}")
    return 0


def cmd_content_pages(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        payload = ContentService(project).list_pages()
    if args.json:
        _print_json(payload)
        return 0
    if not payload["pages"]:
        print("no planned pages")
        return 0
    for page in payload["pages"]:
        latest = page.get("latestSnapshot") or {}
        print(
            f"{page['pageId']}  {page['workingTitle']}  {page['targetUrl']}  "
            f"groups={len(page.get('assignments') or [])}  "
            f"snapshot={latest.get('inputSnapshotId') or '-'}"
        )
    return 0


def cmd_content_artifacts(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        payload = ArtifactService(project).read_page(
            args.page,
            input_snapshot_id=args.snapshot or "",
            task_id=args.task or "",
        )
    _print_json(payload)
    return 0


def cmd_content_export(args: argparse.Namespace) -> int:
    with _open(args, readonly=False) as project:
        receipt = ExportService(project).export_page(
            args.page,
            args.output,
            mode=args.mode,
            task_id=args.task or "",
            input_snapshot_id=args.snapshot or "",
        )
    _print_json(receipt)
    return 0


def cmd_content_exports(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        payload = ExportService(project).list_exports(args.page or "")
    _print_json(payload)
    return 0


def cmd_content_sources(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        payload = SourceStore(project.path).list_sources(
            page_id=args.page or "",
            task_id=args.task or "",
            limit=args.limit,
            offset=args.offset,
        )
    _print_json(payload)
    return 0


def cmd_content_source(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        payload = SourceStore(project.path).read_chunk(
            args.source_id, offset=args.offset, limit=args.limit
        )
    _print_json(payload)
    return 0


def cmd_content_artifact(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        payload = ArtifactService(project).read_content(
            args.version_id, offset=args.offset, limit=args.limit
        )
    _print_json(payload)
    return 0


def cmd_content_tasks(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        payload = TaskService(project).list_tasks(args.page or None)
    _print_json(payload)
    return 0


def cmd_content_task(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        payload = TaskService(project).get_task(args.task_id)
    _print_json(payload)
    return 0


def cmd_content_task_events(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        payload = TaskService(project).read_events(
            args.task_id, after=args.after, limit=args.limit
        )
    _print_json(payload)
    return 0


def cmd_content_batches(args: argparse.Namespace) -> int:
    from .content_batch import BatchService

    with _open(args, readonly=True) as project:
        payload = BatchService(project).list()
    _print_json(payload)
    return 0


def cmd_content_batch(args: argparse.Namespace) -> int:
    from .content_batch import BatchService

    with _open(args, readonly=True) as project:
        payload = BatchService(project).get(args.batch_id)
    _print_json(payload)
    return 0


def cmd_content_llm_profile(args: argparse.Namespace) -> int:
    from .content_llm_store import LLMProfileStore

    stored = LLMProfileStore().load()
    if stored is None:
        _print_json({"configured": False, "profile": None})
        return 0
    _print_json({"configured": True, "profile": stored})
    return 0


def _cli_llm_profile() -> dict[str, Any] | None:
    from .content_llm_store import LLMProfileStore, LLMProfileStoreError

    try:
        return LLMProfileStore().load()
    except LLMProfileStoreError as exc:
        raise ContentError(str(exc)) from exc


def cmd_content_llm_profile_set(args: argparse.Namespace) -> int:
    from .content_llm import LLMProfileError, profile_from_mapping
    from .content_llm_store import LLMProfileStore, LLMProfileStoreError

    # KA-AUTO-10: the CLI never takes a raw key.  Only an ``env:NAME``/``os:NAME``
    # reference is accepted; the value is resolved server-side at call time.
    secret_ref = args.secret_ref.strip()
    profile = {
        "base_url": args.base_url.strip(),
        "model": args.model.strip(),
        "secret_ref": secret_ref,
        "timeout_seconds": float(args.timeout_seconds),
        "max_output_tokens": int(args.max_output_tokens),
        "context_window_tokens": args.context_window_tokens,
        "temperature": args.temperature,
        "allow_loopback": args.allow_loopback,
        "input_token_bound": args.input_token_bound,
    }
    try:
        validated = profile_from_mapping(profile)
        saved = LLMProfileStore().save(validated.to_dict())
    except (LLMProfileError, LLMProfileStoreError) as exc:
        raise ContentError(str(exc)) from exc
    _print_json({"ok": True, "profile": saved})
    return 0


def cmd_content_task_prepare(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        payload = TaskService(project).prepare(
            args.page,
            goal=args.goal,
            provider=args.provider,
            commission_draft=args.commission,
            execution_mode=args.execution_mode,
            llm_profile=_cli_llm_profile(),
            max_total_tokens=args.max_total_tokens,
            commission_reason=args.commission_reason,
        )
    _print_json(payload)
    return 0


def cmd_content_task_start(args: argparse.Namespace) -> int:
    with _open(args, readonly=False) as project:
        payload = TaskService(project).start(
            args.page,
            goal=args.goal,
            provider=args.provider,
            commission_draft=args.commission,
            idempotency_key=args.idempotency_key,
            expected_plan_digest=args.plan_digest,
            expected_input_snapshot_id=args.snapshot or "",
            expected_page_record_revision=args.page_record_revision,
            execution_mode=args.execution_mode,
            llm_profile=_cli_llm_profile(),
            max_total_tokens=args.max_total_tokens,
            commission_reason=args.commission_reason,
        )
    _print_json(payload)
    return 0


def cmd_content_task_control(args: argparse.Namespace) -> int:
    """pause/cancel/resume/recover — мутации задачи через тот же сервис."""
    with _open(args, readonly=False) as project:
        service = TaskService(project)
        if args.task_action == "recover":
            payload = service.recover(
                args.task_id,
                args.recover_action,
                attempt_id=args.attempt_id,
                candidate_url=args.candidate_url,
                reason=args.reason,
                allow_paid=args.allow_paid,
                expected_job_revision=args.job_revision,
            )
        else:
            method = {
                "pause": service.request_pause,
                "cancel": service.request_cancel,
                "resume": service.resume,
            }[args.task_action]
            payload = method(args.task_id)
    _print_json(payload)
    return 0


def _cli_batch_prepare(project: KapProject, args: argparse.Namespace) -> dict[str, Any]:
    from .content_batch import BatchService
    from .content_llm import LLMProfileError, profile_digest, profile_from_mapping

    raw = _cli_llm_profile()
    if raw is None:
        raise ContentError("LLM profile is not configured")
    try:
        profile = profile_from_mapping(raw)
    except LLMProfileError as exc:
        raise ContentError(str(exc)) from exc
    content = ContentService(project)
    pages = []
    for page_id in args.page:
        snapshot = content.latest_snapshot(page_id)
        if snapshot is None:
            raise ContentError(f"no input snapshot for page {page_id}")
        page = content.get_page(page_id)
        pages.append(
            {
                "pageId": page_id,
                "pageTitle": page.get("workingTitle"),
                "inputSnapshotId": snapshot.get("inputSnapshotId"),
                "pageRecordRevision": snapshot.get("pageRecordRevision"),
            }
        )
    return BatchService(project).prepare(
        pages,
        goal=args.goal,
        provider=args.provider,
        profile_digest=profile_digest(profile),
        secret_ref=profile.secret_ref,
        max_total_tokens=args.max_total_tokens,
        commission_draft=args.commission,
        idempotency_key=args.idempotency_key,
        profile=profile.nonsecret(),
    )


def cmd_content_batch_prepare(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        payload = _cli_batch_prepare(project, args)
    _print_json(payload)
    return 0


def cmd_content_batch_start(args: argparse.Namespace) -> int:
    from .content_batch import BatchService

    with _open(args, readonly=True) as project:
        preview = _cli_batch_prepare(project, args)
    with _open(args, readonly=False) as project:
        payload = BatchService(project).start(
            preview["plan"],
            expected_plan_digest=args.plan_digest,
            idempotency_key=args.idempotency_key,
        )
    _print_json(payload)
    return 0


def cmd_content_batch_control(args: argparse.Namespace) -> int:
    from .content_batch import BatchService

    with _open(args, readonly=False) as project:
        payload = getattr(BatchService(project), args.batch_action)(args.batch_id)
    _print_json(payload)
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    if args.clear and args.group is not None:
        raise KapError("--clear clears the left tab; omit --group")
    with _open(args) as project:
        if args.clear and not _confirm_clear(
            "Очистить фразы левой вкладки перед импортом?"
        ):
            print("aborted")
            return 1
        result = project.import_phrases(
            args.file,
            args.group,
            column=args.column,
            fmt=args.format,
            sheet=args.sheet,
            clear=args.clear,
        )
        if args.clear:
            print("cleared the left tab")
        print(
            f"imported {result['added']} phrase(s), skipped {result['skipped']} duplicate(s)"
        )
        if result["skipped_texts"] and args.verbose:
            for text in result["skipped_texts"]:
                print(f"  skipped: {text}")
    return 0


def cmd_add_group(args: argparse.Namespace) -> int:
    with _open(args) as project:
        group_id = project.create_group(args.name, args.parent, tab=args.tab)
        print(f"created group {group_id}: {args.name}")
    return 0


def cmd_rename(args: argparse.Namespace) -> int:
    with _open(args) as project:
        project.rename_group(args.group, args.name, tab=args.tab)
        print(f"renamed group {args.group} to {args.name}")
    return 0


def cmd_move(args: argparse.Namespace) -> int:
    with _open(args) as project:
        project.move_group(args.group, args.parent, tab=args.tab)
        print(f"moved group {args.group} under {args.parent}")
    return 0


def cmd_delete(args: argparse.Namespace) -> int:
    with _open(args) as project:
        if args.group is not None:
            if not _confirm(
                f"delete group {args.group}"
                + (" and its subtree" if args.recursive else "")
                + "?",
                args.yes,
            ):
                print("aborted")
                return 1
            project.delete_group(args.group, recursive=args.recursive, tab=args.tab)
            print(f"deleted group {args.group}")
        else:
            if not _confirm(f"delete phrase row {args.phrase}?", args.yes):
                print("aborted")
                return 1
            project.delete_phrase(args.phrase)
            print(f"deleted phrase row {args.phrase}")
    return 0


def cmd_split_lang(args: argparse.Namespace) -> int:
    with _open(args) as project:
        summary = project.split_mixed_languages(min_phrases=args.min)
        if args.json:
            _print_json(summary)
            return 0
        print(f"threshold: {summary['min_phrases']} phrase(s)")
        print(f"groups examined: {summary['groups_examined']}")
        print(f"groups split:    {summary['groups_split']}")
        print(f"groups created:  {summary['groups_created']}")
        print(f"phrases moved:   {summary['phrases_moved']}")
        if summary.get("created_categories"):
            print(f"categories created: {summary['created_categories']}")
        for plan in summary["plans"]:
            targets = ", ".join(
                f"{code}={count}" for code, count in plan["targets"].items()
            )
            print(f"  {plan['group_id']}: {plan['group_name']} -> {targets}")
        if summary.get("backup"):
            print(f"backup: {summary['backup']}")
    return 0


def cmd_lang_groups(args: argparse.Namespace) -> int:
    with _open(args, readonly=args.dry_run) as project:
        summary = project.organize_by_language(dry_run=args.dry_run)
        if args.json:
            _print_json(summary)
            return 0
        print(f"groups to place: {summary['groups']}")
        for code, count in summary["distribution"].items():
            print(f"  {languages.language_label(code)}: {count}")
        if summary["missing_categories"]:
            print(f"missing categories: {', '.join(summary['missing_categories'])}")
        if args.dry_run:
            for move in summary["moves"]:
                print(f"  {move['group_id']}: {move['name']} -> {move['label']}")
            print("dry run: nothing written")
        else:
            print(f"moved: {summary.get('moved', 0)}")
            if summary.get("backup"):
                print(f"backup: {summary['backup']}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        report = project.validate()
        if args.json:
            _print_json(report)
            return 0 if report["ok"] else 1
        print(f"integrity_check: {report['integrity_check']}")
        print(f"foreign_key_check: {len(report['foreign_key_check'])} violation(s)")
        print(f"dangling parents: {report['dangling_parents']}")
        print(f"invalid PhraseID: {report['invalid_phrase_ids']}")
        print(f"empty groups: {report['empty_groups']}")
        counts = report["counts"]
        print("counts: " + ", ".join(f"{key}={value}" for key, value in counts.items()))
        if report["problems"]:
            print("problems:")
            for problem in report["problems"]:
                print(f"  - {problem}")
        if report["warnings"]:
            print("warnings:")
            for warning in report["warnings"]:
                print(f"  - {warning}")
        print("ok" if report["ok"] else "FAILED")
        return 0 if report["ok"] else 1


def cmd_vacuum(args: argparse.Namespace) -> int:
    with _open(args) as project:
        before = project.path.stat().st_size
        if not _confirm("vacuum the project database?", args.yes):
            print("aborted")
            return 1
        project.vacuum()
        after = project.path.stat().st_size
        saved = (before - after) / 1024 / 1024
        print(
            f"vacuumed: {before / 1024 / 1024:.2f} MiB -> {after / 1024 / 1024:.2f} MiB "
            f"(saved {saved:.2f} MiB)"
        )
        report = project.validate()
        print(f"integrity_check: {report['integrity_check']}")
    return 0


def cmd_serp_import(args: argparse.Namespace) -> int:
    with _open(args) as project:
        count = SerpRepository(project).import_csv(args.file, args.engine, args.top_n)
    print(f"imported {count} SERP rows from {args.file}")
    return 0


def cmd_serp_export(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        count = SerpRepository(project).export_csv(
            args.output, args.group, top_n=args.top_n
        )
    print(f"exported {count} SERP rows to {args.output}")
    return 0


def cmd_serp_top(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        rows = SerpRepository(project).top_urls(
            args.group, args.limit, engine=args.engine, by_host=args.by_host
        )
    if args.json:
        _print_json([{"url": url, "phrases": count} for url, count in rows])
        return 0
    if not rows:
        print("no SERP URLs")
        return 0
    for url, count in rows:
        print(f"{count:>6}  {url}")
    return 0


def cmd_stopwords(args: argparse.Namespace) -> int:
    with _open(
        args,
        readonly=not (args.create or args.add is not None or args.apply is not None),
    ) as project:
        tools = CleaningTools(project)
        if args.create:
            list_id = tools.create_stop_word_list(args.create)
            print(f"created stop-word list {list_id}: {args.create}")
            return 0
        if args.add is not None:
            if not args.word:
                raise KapError("--add needs at least one --word")
            count = tools.add_stop_words(args.add, args.word)
            print(f"added {count} stop word(s) to list {args.add}")
            return 0
        if args.apply is not None:
            ids = tools.apply_stop_words(args.apply, args.scope, args.wordform)
            if args.delete and ids:
                tools.trash(ids)
            if args.json:
                _print_json({"matched": ids, "deleted": bool(args.delete and ids)})
            else:
                print(f"matched {len(ids)} phrase(s)")
                if args.delete:
                    print(f"moved {len(ids)} phrase(s) to trash")
            return 0
        lists = tools.stop_word_lists()
        if args.list is not None:
            lists = [item for item in lists if item["id"] == args.list]
        if args.json:
            _print_json(lists)
            return 0
        if not lists:
            print("no stop-word lists")
            return 0
        for item in lists:
            print(f"{item['id']:>4}  {item['name']}  ({item['count']} words)")
            for word in item["words"]:
                print(f"      {word}")
    return 0


def cmd_duplicates(args: argparse.Namespace) -> int:
    with _open(args, readonly=not (args.mark or args.delete)) as project:
        tools = CleaningTools(project)
        groups = tools.find_duplicates(
            args.mode, scope=args.scope, exclude_words=args.exclude_word
        )
        if args.mark:
            count = tools.mark_duplicates(groups, args.keep, delete=args.delete)
            print(f"marked {count} duplicate phrase(s)")
            return 0
        if args.json:
            _print_json(groups)
            return 0
        if not groups:
            print("no duplicates")
            return 0
        for index, group in enumerate(groups, 1):
            print(f"{index:>4}  " + ", ".join(str(phrase_id) for phrase_id in group))
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        ids = CleaningTools(project).find(
            args.query, args.regex, args.case_sensitive, args.scope
        )
    if args.json:
        _print_json(ids)
        return 0
    if not ids:
        print("no matches")
        return 0
    for phrase_id in ids:
        print(phrase_id)
    return 0


def cmd_replace(args: argparse.Namespace) -> int:
    with _open(args) as project:
        if not _confirm(f"replace {args.query!r} with {args.replacement!r}?", args.yes):
            print("aborted")
            return 1
        count = CleaningTools(project).replace(
            args.query,
            args.replacement,
            args.regex,
            args.case_sensitive,
            args.scope,
        )
    print(f"replaced {count} phrase(s)")
    return 0


def cmd_filter(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        ids = CleaningTools(project).filter_phrases(
            args.expression, args.tab, include_groups=args.include_groups
        )
    if args.json:
        _print_json(ids)
        return 0
    if not ids:
        print("no matches")
        return 0
    for phrase_id in ids:
        print(phrase_id)
    return 0


def cmd_cluster(args: argparse.Namespace) -> int:
    with _open(args, readonly=args.dry_run) as project:
        conn = project.connection
        if args.group is not None:
            phrase_ids = [
                int(row[0])
                for row in conn.execute(
                    "WITH RECURSIVE tree(id) AS ("
                    "  SELECT id FROM ResTable WHERE id = ? AND isGroup = 1"
                    "  UNION ALL"
                    "  SELECT r.id FROM ResTable r JOIN tree t ON r.parentID = t.id "
                    "  WHERE r.isGroup = 1"
                    ") "
                    "SELECT DISTINCT s.id_phrase FROM SprUrls s "
                    "JOIN Phrases p ON p.Id = s.id_phrase "
                    "JOIN ResTable leaf ON leaf.PhraseID = s.id_phrase AND leaf.isGroup = 0 "
                    "JOIN tree ON tree.id = leaf.parentID "
                    "WHERE s.Disabled = 0",
                    (args.group,),
                )
            ]
        else:
            visible_filter = " AND p.Visible = 1" if args.scope == "visible" else ""
            phrase_ids = [
                int(row[0])
                for row in conn.execute(
                    "SELECT DISTINCT s.id_phrase FROM SprUrls s "
                    "JOIN Phrases p ON p.Id = s.id_phrase "
                    f"WHERE s.Disabled = 0{visible_filter}"
                )
            ]
        if not phrase_ids:
            print("no phrases with SERP data")
            return 0
        # Оракул — один движок на прогон.  --all-engines — явное расширение union.
        cluster_engine = None if args.all_engines else args.engine
        engine_label = "all" if cluster_engine is None else args.engine
        engine = ClusterEngine(project)
        if args.site:
            results = engine.cluster_by_site(
                phrase_ids,
                args.site,
                strength=args.strength,
                top_n=args.top_n,
                exclusions=set(args.exclude),
                engine=cluster_engine,
            )
        else:
            results = engine.cluster(
                phrase_ids,
                mode=args.mode,
                strength=args.strength,
                migration=not args.no_migration,
                markers=set(args.marker),
                top_n=args.top_n,
                exclusions=set(args.exclude),
                engine=cluster_engine,
            )
        assigned = sum(len(result.phrase_ids) for result in results)
        if args.json:
            payload = {
                "mode": "site" if args.site else args.mode,
                "strength": args.strength,
                "engine": engine_label,
                "clusters": len(results),
                "assigned": assigned,
                "stats": engine.last_stats,
                "written": None if args.dry_run else "pending",
            }
        if args.dry_run:
            if args.json:
                _print_json(payload)
            else:
                print(
                    f"dry run: {len(results)} clusters, {assigned} phrases, "
                    f"engine {engine_label} ({engine.last_stats})"
                )
            return 0
        if not _confirm(
            f"replace the visible cluster tree with {len(results)} clusters?", args.yes
        ):
            print("aborted")
            return 1
        written = apply_clusters(
            project,
            results,
            replace=not args.append,
            visible_scope=(args.scope == "visible" and args.group is None),
        )
        if args.json:
            payload["written"] = written
            _print_json(payload)
            return 0
        print(
            f"clustered {written['phrases']} phrases into {written['clusters']} clusters "
            f"(deleted {written['deleted']} old, engine {engine_label})"
        )
        tops = {}
        for result in results:
            if result.top_phrase not in tops:
                row = conn.execute(
                    "SELECT Phrase FROM Phrases WHERE Id = ?", (result.top_phrase,)
                ).fetchone()
                tops[result.top_phrase] = (
                    crypto.decrypt_text(row[0]) if row is not None else "?"
                )
        for result in results[:20]:
            print(f"{len(result.phrase_ids):>5}  {tops.get(result.top_phrase, '?')}")
        if len(results) > 20:
            print(f"... and {len(results) - 20} more")
    return 0


def cmd_filter_params(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        ids = CleaningTools(project).filter_by_parameters(args.expression, args.tab)
    if args.json:
        _print_json(ids)
        return 0
    for phrase_id in ids:
        print(phrase_id)
    return 0


def cmd_no_serp(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        ids = CleaningTools(project).phrases_without_serp(args.tab)
    if args.json:
        _print_json(ids)
        return 0
    for phrase_id in ids:
        print(phrase_id)
    return 0


def cmd_find_groups(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        ids = CleaningTools(project).find_groups(args.query, args.tab)
    if args.json:
        _print_json(ids)
        return 0
    for group_id in ids:
        print(group_id)
    return 0


def cmd_mark(args: argparse.Namespace) -> int:
    with _open(args) as project:
        tools = CleaningTools(project)
        if args.expression:
            if args.params:
                ids = tools.filter_by_parameters(args.expression, args.tab)
            else:
                ids = tools.filter_phrases(args.expression, args.tab)
        else:
            ids = args.phrase
        count = tools.set_marker(ids, not args.unmark)
    print(f"{'unmarked' if args.unmark else 'marked'} {count} phrase(s)")
    return 0


def cmd_positions(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        columns = PositionStore(project).columns()
    if args.json:
        _print_json(
            [
                {
                    "name": column.name,
                    "url": column.url,
                    "top": column.top,
                    "region_id": column.region_id,
                    "language": column.language,
                }
                for column in columns
            ]
        )
        return 0
    if not columns:
        print("no position columns")
        return 0
    for column in columns:
        print(
            f"{column.name}  url={column.url or '-'}  top={column.top}  "
            f"region={column.region_id}  language={column.language or '-'}"
        )
    return 0


def cmd_positions_check(args: argparse.Namespace) -> int:
    settings = CollectionSettings.from_settings_db()
    # TOP, region, domain, language and device are per-column settings
    # (ColumnPosition.Settings); only explicit CLI flags override them.  The
    # engine is a column property (``ParsingType``), so the collector URL
    # follows the column instead of a CLI choice.
    with _open(args) as project:
        store = PositionStore(project)
        engine = store.engine_for(args.column) or "google"
        base_url = args.base_url or (
            settings.google_url if engine == "google" else settings.yandex_url
        )
        collector = XmlRiverCollector(
            base_url,
            user=args.user,
            key=args.key,
            proxy=args.proxy,
        )
        written = store.check(
            collector,
            args.column,
            args.phrase,
            top_n=args.top_n,
            region=args.region,
            domain=args.domain,
            language=args.language,
            device=args.device,
        )
    print(f"checked {written} phrases, wrote {written} position rows")
    return 0


def cmd_positions_import(args: argparse.Namespace) -> int:
    with _open(args) as project:
        count = formats.import_positions(
            project,
            args.file,
            column_name=args.column,
            search_system=args.search_system,
        )
    print(f"imported {count} position row(s) from {args.file}")
    return 0


def cmd_positions_add_column(args: argparse.Namespace) -> int:
    with _open(args) as project:
        rowid = PositionStore(project).add_column(
            PositionColumn(
                name=args.name,
                url=args.url,
                top=args.top,
                subdomain=1 if args.subdomain else 0,
                google_domain=args.domain,
                region_id=args.region,
                language=args.language,
                device=args.device,
            ),
            engine=args.engine,
        )
    print(f"created position column {args.name!r} (rowid {rowid})")
    return 0


def cmd_positions_duplicate(args: argparse.Namespace) -> int:
    with _open(args) as project:
        rowid = PositionStore(project).duplicate_column(
            args.name, args.new_name, copy_history=args.copy_history
        )
    print(
        f"duplicated position column {args.name!r} as {args.new_name!r} (rowid {rowid})"
    )
    return 0


def cmd_positions_history(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        rows = PositionStore(project).history_matrix(args.column, args.phrase)
    if args.json:
        _print_json(rows)
        return 0
    if not rows:
        print("no history")
        return 0
    for row in rows:
        values = row.get("values", {})
        dates = sorted({date for column in values.values() for date in column})
        print(f"{row['phrase_id']:>8}  {row['phrase']}  {row.get('target_url', '')}")
        for date in dates:
            parts = [
                f"{column}={values[column][date]}"
                for column in values
                if date in values[column]
            ]
            print(f"          {date}  " + "  ".join(parts))
    return 0


def cmd_positions_url_parts(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        rows = PositionStore(project).url_part_analysis(args.column, args.part)
    if args.json:
        _print_json([{"part": part, "count": count} for part, count in rows])
        return 0
    if not rows:
        print("no positions")
        return 0
    for part, count in rows:
        print(f"{count:>8}  {part}")
    return 0


def cmd_positions_report(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        count = PositionStore(project).report(args.output, args.column)
    print(f"exported {count} phrase(s) to {args.output}")
    return 0


def cmd_niche_top(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        rows = NicheAnalysis(project).top_thematic(
            args.min, args.limit, engine=args.engine
        )
    if args.json:
        _print_json(
            [
                {"host": host, "mentions": mentions, "phrases": phrases}
                for host, mentions, phrases in rows
            ]
        )
        return 0
    if not rows:
        print("no hosts")
        return 0
    for host, mentions, phrases in rows:
        print(f"{mentions:>8}  {phrases:>8}  {host}")
    return 0


def cmd_niche_urls(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        niche = NicheAnalysis(project)
        if args.cluster is not None:
            rows = niche.top_urls_for_cluster(args.cluster, args.engine, args.top_n)
        else:
            rows = niche.top_urls(args.group, args.engine, args.top_n)
    if args.json:
        _print_json([{"url": url, "phrases": count} for url, count in rows])
        return 0
    if not rows:
        print("no URLs")
        return 0
    for url, count in rows:
        print(f"{count:>6}  {url}")
    return 0


def cmd_niche_phrase(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        rows = NicheAnalysis(project).top_urls_for_phrase(
            args.phrase, args.engine, args.top_n
        )
    if args.json:
        _print_json([{"url": url, "position": position} for url, position in rows])
        return 0
    if not rows:
        print("no URLs")
        return 0
    for url, position in rows:
        print(f"{position:>4}  {url}")
    return 0


def cmd_kc4_read(args: argparse.Namespace) -> int:
    imported = formats.read_kc4(args.file)
    if args.json:
        _print_json(
            {
                "path": imported.path,
                "container": imported.container,
                "groups": len(imported.groups),
                "phrases": len(imported.phrases),
                "engines": imported.engines,
                "warnings": imported.warnings,
                "meta": imported.meta,
            }
        )
        return 0
    print(f"container: {imported.container}")
    print(f"groups:    {len(imported.groups)}")
    print(f"phrases:   {len(imported.phrases)}")
    print(f"engines:   {', '.join(imported.engines) or '-'}")
    for warning in imported.warnings:
        print(f"warning:   {warning}")
    return 0


def cmd_kc4_import(args: argparse.Namespace) -> int:
    with _open(args) as project:
        summary = formats.import_kc4(project, args.file, args.parent)
    print(
        f"imported {summary['phrases']} phrases, {summary['groups']} groups, "
        f"{summary['serp_rows']} SERP rows, {summary['params']} parameters"
    )
    for warning in summary["warnings"]:
        print(f"warning: {warning}")
    return 0


def cmd_export_kc_xml(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        count = formats.write_kc_xml(
            project, args.output, args.group, marked_only=args.marked_only
        )
    print(f"exported {count} phrases to {args.output}")
    return 0


def cmd_export_vendor(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        count = formats.export_three_sheet(
            project, args.output, marked_only=args.marked_only
        )
    print(f"exported {count} phrases to {args.output}")
    return 0


def cmd_export_top_urls(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        count = formats.export_top_urls(
            project,
            args.output,
            group_id=args.group,
            cluster_id=args.cluster,
            engine=args.engine,
            top_n=args.top_n,
        )
    print(f"exported {count} phrase-position rows to {args.output}")
    return 0


def cmd_niche_details(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        rows = NicheAnalysis(project).top_urls_with_phrases(
            group_id=args.group,
            cluster_id=args.cluster,
            engine=args.engine,
            top_n=args.top_n,
        )
    if args.json:
        _print_json(rows)
        return 0
    if not rows:
        print("no URLs")
        return 0
    for item in rows:
        print(f"{item['count']:>6}  {item['url']}")
        for phrase in item["phrases"]:
            print(f"          {phrase['position']:>3}  {phrase['text']}")
    return 0


def cmd_import_structure(args: argparse.Namespace) -> int:
    with _open(args) as project:
        count = formats.import_structure_txt(project, args.file, args.parent)
    print(f"imported {count} groups from {args.file}")
    return 0


def cmd_merge(args: argparse.Namespace) -> int:
    mapping: dict[str, str] = {}
    for item in args.mapping:
        key, sep, value = item.partition("=")
        if not sep:
            raise KapError(f"invalid mapping {item!r}; expected SOURCE=TARGET")
        mapping[key] = value
    with _open(args) as target:
        with KapProject(args.source, readonly=True) as source:
            summary = formats.merge_projects(target, source, mapping)
    print(
        f"merged: {summary['phrases_added']} phrases added, "
        f"{summary['phrases_reused']} reused, {summary['groups_added']} groups, "
        f"{summary['clusters_added']} clusters, {summary['serp_rows_added']} SERP rows"
    )
    return 0


def cmd_export_serp_vendor(args: argparse.Namespace) -> int:
    with _open(args, readonly=True) as project:
        count = formats.export_serp_csv(
            project, args.output, args.group, top_n=args.top_n
        )
    print(f"exported {count} SERP rows to {args.output}")
    return 0


def cmd_collect_serp(args: argparse.Namespace) -> int:
    settings = CollectionSettings.from_settings_db()
    base_url = args.base_url or (
        settings.google_url if args.engine == "google" else settings.yandex_url
    )
    top_n = args.top_n or (
        settings.google_top if args.engine == "google" else settings.yandex_top
    )
    collector = XmlRiverCollector(
        base_url,
        user=args.user,
        key=args.key,
        proxy=args.proxy,
    )
    data = collector.collect_serp(
        args.phrase,
        args.engine,
        top_n,
        region=args.region,
        domain=args.domain,
        language=args.language,
        device=args.device,
    )
    stored = 0
    skipped: list[str] = []
    with _open(args, readonly=args.dry_run) as project:
        repo = SerpRepository(project)
        resolve_group = None if args.dry_run else args.group
        for text, urls in data.items():
            phrase_id = _resolve_phrase_id(project, text, resolve_group)
            if phrase_id is None:
                skipped.append(text)
                continue
            if not args.dry_run:
                # Oracle evidence: the vendor skips phrases that already have
                # SERP rows for the engine unless "re-collect" is requested.
                if not args.recollect and repo.has_rows(phrase_id, args.engine):
                    skipped.append(text)
                    continue
                stored += repo.set_phrase_urls(phrase_id, args.engine, urls, args.top_n)
    print(
        f"collected {len(data)} phrases (engine {args.engine}), "
        f"stored {stored} SERP rows, skipped {len(skipped)}"
    )
    for text in skipped:
        print(f"skipped: {text}")
    return 0


def cmd_collect_wordstat(args: argparse.Namespace) -> int:
    settings = CollectionSettings.from_settings_db()
    collector = XmlRiverCollector(
        args.base_url or settings.wordstat_url,
        user=args.user,
        key=args.key,
        proxy=args.proxy,
    )
    data, edges = collector.collect_wordstat_with_edges(
        args.phrase,
        region=args.region
        if args.region is not None
        else settings.wordstat_region or None,
        pages=args.pages or settings.ws_pages,
        depth=args.depth if args.depth is not None else settings.ws_depth,
        column=args.column_side,
        freq_min=args.freq_min if args.freq_min is not None else settings.ws_freq_min,
        freq_max=args.freq_max if args.freq_max is not None else settings.ws_freq_max,
    )
    updated = 0
    skipped: list[str] = []
    with _open(args, readonly=args.dry_run) as project:
        conn = project.connection
        columns = {
            str(row[1]) for row in conn.execute("PRAGMA table_info(ParValueImp)")
        }
        if args.column not in columns:
            raise KapError(f"ParValueImp has no column {args.column!r}")
        resolve_group = None if args.dry_run else args.group
        writer = CollectionWriter(project)
        for text, frequency in data.items():
            phrase_id = _resolve_phrase_id(project, text, resolve_group)
            if phrase_id is None:
                skipped.append(text)
                continue
            if not args.dry_run:
                # Route through the writer so P_NxDate is stamped like the
                # original does; a raw UPDATE leaves the old measurement date.
                writer.write_frequencies(
                    text, {"base": frequency}, columns={"base": args.column}
                )
            updated += 1
        if not args.dry_run:
            # COL-17: persist the seed -> refinement tree as PhrasesWordstat
            # edges; the writer keeps the seed root and replaces stale edges.
            for seed, children in edges.items():
                writer.write_wordstat_edges(seed, children)
            conn.commit()
    print(
        f"collected {len(data)} frequencies, updated {updated}, skipped {len(skipped)}"
    )
    for text in skipped:
        print(f"skipped: {text}")
    return 0


def cmd_collect_suggestions(args: argparse.Namespace) -> int:
    settings = CollectionSettings.from_settings_db()
    base_url = args.base_url or (
        settings.google_url if args.engine == "google" else settings.yandex_url
    )
    collector = XmlRiverCollector(
        base_url,
        user=args.user,
        key=args.key,
        proxy=args.proxy,
    )
    variants = args.variant or ("",)
    suggestions = collector.collect_suggestions(
        args.seed,
        args.engine,
        region=args.region,
        language=args.language,
        variants=variants,
    )
    added = 0
    with _open(args, readonly=args.dry_run) as project:
        if not args.dry_run:
            for text in suggestions:
                project.add_phrase(args.group, text)
                added += 1
    print(f"collected {len(suggestions)} suggestions, added {added}")
    return 0


def cmd_collect_questions(args: argparse.Namespace) -> int:
    settings = CollectionSettings.from_settings_db()
    base_url = args.base_url or (
        settings.google_url if args.engine == "google" else settings.yandex_url
    )
    collector = XmlRiverCollector(
        base_url,
        user=args.user,
        key=args.key,
        proxy=args.proxy,
    )
    data = collector.collect_questions(
        args.phrase,
        args.engine,
        region=args.region,
        language=args.language,
        domain=args.domain,
        count=args.count,
    )
    added = 0
    skipped: list[str] = []
    with _open(args, readonly=args.dry_run) as project:
        for phrase, questions in data.items():
            phrase_id = _resolve_phrase_id(project, phrase, args.group)
            if phrase_id is None:
                skipped.append(phrase)
                continue
            if not args.dry_run:
                for question in questions:
                    project.add_phrase(args.group, question)
                    added += 1
    print(
        f"collected {sum(len(items) for items in data.values())} questions "
        f"for {len(data)} phrases, added {added}, skipped {len(skipped)}"
    )
    return 0


def cmd_web(args: argparse.Namespace) -> int:
    project_path = Path(args.project).expanduser().resolve()
    if not project_path.exists():
        print(f"error: project not found: {project_path}", file=sys.stderr)
        return 1
    try:
        from .web import app as web_app
    except ImportError as exc:
        print(
            "error: the web UI is not available in this installation "
            f"({exc}).\n"
            "Install its dependencies with:\n"
            "    python -m pip install fastapi uvicorn jinja2 python-multipart",
            file=sys.stderr,
        )
        return 2
    factory = getattr(web_app, "create_app", None)
    if factory is None:
        print(
            "error: keyassort.web.app does not expose create_app(); "
            "the web package is out of sync with the CLI",
            file=sys.stderr,
        )
        return 2
    try:
        trusted = [] if args.host in ("0.0.0.0", "::") else [args.host]
        application = factory(
            str(project_path), readonly=args.readonly, trusted_hosts=trusted
        )
    except TypeError:
        application = factory()
    try:
        import uvicorn
    except ImportError:
        print(
            "error: uvicorn is required to run the web UI: pip install uvicorn",
            file=sys.stderr,
        )
        return 2
    print(f"serving {project_path.name} on http://{args.host}:{args.port}")
    uvicorn.run(application, host=args.host, port=args.port, reload=args.reload)
    return 0


# ----------------------------------------------------------------------
# parser
# ----------------------------------------------------------------------
def _add_tab(parser: argparse.ArgumentParser, default: str = RESULT_TAB) -> None:
    parser.add_argument(
        "--tab", choices=_TAB_CHOICES, default=default, help="tree to operate on"
    )


def _add_readonly(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--readonly",
        action="store_true",
        help="open the project read-only (default for read commands)",
    )


def _add_collect_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--base-url", default=None, help="XMLRiver account URL")
    parser.add_argument("--user", default=None, help="XMLRiver user id")
    parser.add_argument("--key", default=None, help="XMLRiver API key")
    parser.add_argument("--proxy", default=None, help="HTTP proxy URL")


def build_parser() -> argparse.ArgumentParser:
    """Build the ``ka`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="ka",
        description="Inspect and edit KeyAssort .kap keyword projects.",
    )
    parser.add_argument(
        "--version", action="version", version=f"keyassort-oss {__version__}"
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    new = subparsers.add_parser("new", help="create a new empty project")
    new.add_argument("project")
    new.add_argument("--force", action="store_true", help="replace an existing file")
    new.set_defaults(func=cmd_new)

    info = subparsers.add_parser("info", help="project summary")
    info.add_argument("project")
    info.add_argument("--json", action="store_true", help="machine readable output")
    info.set_defaults(func=cmd_info)

    tree = subparsers.add_parser("tree", help="show the group tree")
    tree.add_argument("project")
    tree.add_argument("--json", action="store_true")
    tree.add_argument("--depth", type=int, default=None, help="limit the nesting depth")
    _add_tab(tree)
    tree.set_defaults(func=cmd_tree)

    groups = subparsers.add_parser("groups", help="list groups")
    groups.add_argument("project")
    groups.add_argument(
        "--parent", type=int, default=None, help="only children of this group"
    )
    groups.add_argument("--language", default=None, help="filter by language code")
    groups.add_argument("--json", action="store_true")
    _add_tab(groups)
    groups.set_defaults(func=cmd_groups)

    phrases = subparsers.add_parser("phrases", help="list or search phrases")
    phrases.add_argument("project")
    phrases.add_argument("--group", type=int, default=None)
    phrases.add_argument("--search", default=None)
    phrases.add_argument("--language", default=None)
    phrases.add_argument("--limit", type=int, default=500)
    phrases.add_argument("--offset", type=int, default=0)
    phrases.add_argument("--recursive", action="store_true", help="include subgroups")
    phrases.add_argument("--json", action="store_true")
    _add_tab(phrases)
    phrases.set_defaults(func=cmd_phrases)

    export = subparsers.add_parser("export", help="export phrases to CSV or XLSX")
    export.add_argument("project")
    export.add_argument("-o", "--output", required=True)
    export.add_argument("--group", type=int, default=None)
    export.add_argument("--format", choices=("csv", "xlsx"), default="csv")
    export.add_argument(
        "--no-recursive", action="store_true", help="only the given group"
    )
    export.set_defaults(func=cmd_export)

    content = subparsers.add_parser(
        "content", help="planned pages, artifacts and private page-pack export"
    )
    content_sub = content.add_subparsers(dest="content_command", required=True)
    content_pages = content_sub.add_parser("pages", help="list planned pages")
    content_pages.add_argument("project")
    content_pages.add_argument("--json", action="store_true")
    content_pages.set_defaults(func=cmd_content_pages)
    content_artifacts = content_sub.add_parser(
        "artifacts", help="show registered artifacts for a page"
    )
    content_artifacts.add_argument("project")
    content_artifacts.add_argument("--page", required=True)
    content_artifacts.add_argument("--snapshot", default="")
    content_artifacts.add_argument("--task", default="")
    content_artifacts.set_defaults(func=cmd_content_artifacts)
    content_export = content_sub.add_parser(
        "export", help="export registered page-pack data to a zip"
    )
    content_export.add_argument("project")
    content_export.add_argument("--page", required=True)
    content_export.add_argument("-o", "--output", required=True)
    content_export.add_argument("--mode", choices=("metadata", "full"), default="full")
    content_export.add_argument("--task", default="")
    content_export.add_argument("--snapshot", default="")
    content_export.set_defaults(func=cmd_content_export)
    content_exports = content_sub.add_parser(
        "exports", help="list durable export receipts"
    )
    content_exports.add_argument("project")
    content_exports.add_argument("--page", default="")
    content_exports.set_defaults(func=cmd_content_exports)
    content_sources = content_sub.add_parser(
        "sources", help="list retained source versions"
    )
    content_sources.add_argument("project")
    content_sources.add_argument("--page", default="")
    content_sources.add_argument("--task", default="")
    content_sources.add_argument("--limit", type=int, default=50)
    content_sources.add_argument("--offset", type=int, default=0)
    content_sources.set_defaults(func=cmd_content_sources)
    content_source = content_sub.add_parser(
        "source", help="read a bounded chunk of a retained body"
    )
    content_source.add_argument("project")
    content_source.add_argument("source_id")
    content_source.add_argument("--offset", type=int, default=0)
    content_source.add_argument("--limit", type=int, default=4000)
    content_source.set_defaults(func=cmd_content_source)
    content_artifact = content_sub.add_parser(
        "artifact", help="read a bounded chunk of a registered artifact"
    )
    content_artifact.add_argument("project")
    content_artifact.add_argument("version_id")
    content_artifact.add_argument("--offset", type=int, default=0)
    content_artifact.add_argument("--limit", type=int, default=4000)
    content_artifact.set_defaults(func=cmd_content_artifact)
    content_tasks = content_sub.add_parser("tasks", help="list content tasks")
    content_tasks.add_argument("project")
    content_tasks.add_argument("--page", default="")
    content_tasks.set_defaults(func=cmd_content_tasks)
    content_task = content_sub.add_parser("task", help="read one content task")
    content_task.add_argument("project")
    content_task.add_argument("task_id")
    content_task.set_defaults(func=cmd_content_task)
    content_events = content_sub.add_parser(
        "events", help="read task events after a sequence number"
    )
    content_events.add_argument("project")
    content_events.add_argument("task_id")
    content_events.add_argument("--after", type=int, default=0)
    content_events.add_argument("--limit", type=int, default=200)
    content_events.set_defaults(func=cmd_content_task_events)
    content_batches = content_sub.add_parser(
        "batches", help="list durable content batches"
    )
    content_batches.add_argument("project")
    content_batches.set_defaults(func=cmd_content_batches)
    content_batch = content_sub.add_parser("batch", help="read one content batch")
    content_batch.add_argument("project")
    content_batch.add_argument("batch_id")
    content_batch.set_defaults(func=cmd_content_batch)
    content_profile = content_sub.add_parser(
        "llm-profile", help="read the nonsecret LLM profile (never the key)"
    )
    content_profile.add_argument("project")
    content_profile.set_defaults(func=cmd_content_llm_profile)

    content_profile_set = content_sub.add_parser(
        "llm-profile-set",
        help="store the nonsecret LLM profile (secret via os/env)",
        allow_abbrev=False,
    )
    content_profile_set.add_argument("project")
    content_profile_set.add_argument("--base-url", required=True)
    content_profile_set.add_argument("--model", required=True)
    content_profile_set.add_argument("--secret-ref", default="")
    content_profile_set.add_argument("--timeout-seconds", type=float, default=120)
    content_profile_set.add_argument("--max-output-tokens", type=int, default=4096)
    content_profile_set.add_argument("--context-window-tokens", type=int, default=None)
    content_profile_set.add_argument("--temperature", type=float, default=None)
    content_profile_set.add_argument("--allow-loopback", action="store_true")
    content_profile_set.add_argument("--input-token-bound", type=int, default=None)
    content_profile_set.set_defaults(func=cmd_content_llm_profile_set)

    _content_goal = ("references", "brief", "draft")

    content_task_prepare = content_sub.add_parser(
        "task-prepare", help="prepare a task and print its confirmed plan"
    )
    content_task_prepare.add_argument("project")
    content_task_prepare.add_argument("--page", required=True)
    content_task_prepare.add_argument("--goal", choices=_content_goal, default="references")
    content_task_prepare.add_argument("--provider", choices=("fake", "jina"), default="jina")
    content_task_prepare.add_argument("--commission", action="store_true")
    content_task_prepare.add_argument(
        "--execution-mode", choices=("manual", "auto"), default="manual"
    )
    content_task_prepare.add_argument("--max-total-tokens", type=int, default=0)
    content_task_prepare.add_argument("--commission-reason", default="")
    content_task_prepare.set_defaults(func=cmd_content_task_prepare)

    content_task_start = content_sub.add_parser(
        "task-start", help="start a task with the confirmed plan digest"
    )
    content_task_start.add_argument("project")
    content_task_start.add_argument("--page", required=True)
    content_task_start.add_argument("--plan-digest", required=True)
    content_task_start.add_argument("--snapshot", default="")
    content_task_start.add_argument("--page-record-revision", type=int, default=None)
    content_task_start.add_argument("--goal", choices=_content_goal, default="references")
    content_task_start.add_argument("--provider", choices=("fake", "jina"), default="jina")
    content_task_start.add_argument("--commission", action="store_true")
    content_task_start.add_argument("--idempotency-key", default="")
    content_task_start.add_argument(
        "--execution-mode", choices=("manual", "auto"), default="manual"
    )
    content_task_start.add_argument("--max-total-tokens", type=int, default=0)
    content_task_start.add_argument("--commission-reason", default="")
    content_task_start.set_defaults(func=cmd_content_task_start)

    content_task_control = content_sub.add_parser(
        "task-control", help="pause, cancel, resume or recover a task"
    )
    content_task_control.add_argument("project")
    content_task_control.add_argument("task_id")
    content_task_control.add_argument(
        "task_action", choices=("pause", "cancel", "resume", "recover")
    )
    content_task_control.add_argument(
        "--recover-action",
        default="",
        help="retry, retry_unknown, replace, skip or accept_limits",
    )
    content_task_control.add_argument("--attempt-id", default="")
    content_task_control.add_argument("--candidate-url", default="")
    content_task_control.add_argument("--reason", default="")
    content_task_control.add_argument("--allow-paid", action="store_true")
    content_task_control.add_argument("--job-revision", type=int, default=None)
    content_task_control.set_defaults(func=cmd_content_task_control)

    content_batch_prepare = content_sub.add_parser(
        "batch-prepare", help="prepare a batch and print its confirmed plan"
    )
    content_batch_prepare.add_argument("project")
    content_batch_prepare.add_argument("--page", action="append", required=True)
    content_batch_prepare.add_argument("--goal", choices=_content_goal, default="draft")
    content_batch_prepare.add_argument("--provider", choices=("fake", "jina"), default="jina")
    content_batch_prepare.add_argument("--max-total-tokens", type=int, required=True)
    content_batch_prepare.add_argument("--commission", action="store_true")
    content_batch_prepare.add_argument("--idempotency-key", default="")
    content_batch_prepare.set_defaults(func=cmd_content_batch_prepare)

    content_batch_start = content_sub.add_parser(
        "batch-start", help="start a batch with the confirmed plan digest"
    )
    content_batch_start.add_argument("project")
    content_batch_start.add_argument("--page", action="append", required=True)
    content_batch_start.add_argument("--plan-digest", required=True)
    content_batch_start.add_argument("--goal", choices=_content_goal, default="draft")
    content_batch_start.add_argument("--provider", choices=("fake", "jina"), default="jina")
    content_batch_start.add_argument("--max-total-tokens", type=int, required=True)
    content_batch_start.add_argument("--commission", action="store_true")
    content_batch_start.add_argument("--idempotency-key", default="")
    content_batch_start.set_defaults(func=cmd_content_batch_start)

    content_batch_control = content_sub.add_parser(
        "batch-control", help="pause, cancel or resume a batch"
    )
    content_batch_control.add_argument("project")
    content_batch_control.add_argument("batch_id")
    content_batch_control.add_argument("batch_action", choices=("pause", "cancel", "resume"))
    content_batch_control.set_defaults(func=cmd_content_batch_control)

    imp = subparsers.add_parser("import", help="import phrases from CSV or XLSX")
    imp.add_argument("project")
    imp.add_argument("file")
    imp.add_argument(
        "--group",
        type=int,
        default=None,
        help="right-pane group id; omit to import into the left pane",
    )
    imp.add_argument("--column", default="0", help="column index or header name")
    imp.add_argument(
        "--format", default=None, help="csv, tsv or xlsx (default: by suffix)"
    )
    imp.add_argument("--sheet", default=None, help="worksheet name for XLSX")
    imp.add_argument(
        "--clear",
        action="store_true",
        help="replace the left-tab phrases first (asks for exact «Да»)",
    )
    imp.add_argument("-v", "--verbose", action="store_true")
    imp.set_defaults(func=cmd_import)

    add_group = subparsers.add_parser("add-group", help="create a group")
    add_group.add_argument("project")
    add_group.add_argument("--name", required=True)
    add_group.add_argument("--parent", type=int, default=0)
    _add_tab(add_group)
    add_group.set_defaults(func=cmd_add_group)

    rename = subparsers.add_parser("rename", help="rename a group")
    rename.add_argument("project")
    rename.add_argument("--group", type=int, required=True)
    rename.add_argument("--name", required=True)
    _add_tab(rename)
    rename.set_defaults(func=cmd_rename)

    move = subparsers.add_parser("move", help="move a group under another parent")
    move.add_argument("project")
    move.add_argument("--group", type=int, required=True)
    move.add_argument("--parent", type=int, required=True)
    _add_tab(move)
    move.set_defaults(func=cmd_move)

    delete = subparsers.add_parser("delete", help="delete a group or a phrase row")
    delete.add_argument("project")
    target = delete.add_mutually_exclusive_group(required=True)
    target.add_argument("--group", type=int, default=None)
    target.add_argument(
        "--phrase", type=int, default=None, help="ResTable row id of a phrase"
    )
    delete.add_argument(
        "--recursive", action="store_true", help="delete the whole subtree"
    )
    delete.add_argument(
        "-y", "--yes", action="store_true", help="do not ask for confirmation"
    )
    _add_tab(delete)
    delete.set_defaults(func=cmd_delete)

    split = subparsers.add_parser("split-lang", help="split mixed-language groups")
    split.add_argument("project")
    split.add_argument(
        "--min", type=int, default=5, help="minimum phrases per subgroup"
    )
    split.add_argument("--json", action="store_true")
    split.set_defaults(func=cmd_split_lang)

    lang_groups = subparsers.add_parser(
        "lang-groups", help="move top-level groups under language categories"
    )
    lang_groups.add_argument("project")
    lang_groups.add_argument("--dry-run", action="store_true")
    lang_groups.add_argument("--json", action="store_true")
    lang_groups.set_defaults(func=cmd_lang_groups)

    validate = subparsers.add_parser("validate", help="check database integrity")
    validate.add_argument("project")
    validate.add_argument("--json", action="store_true")
    validate.set_defaults(func=cmd_validate)

    vacuum = subparsers.add_parser("vacuum", help="rebuild the database file")
    vacuum.add_argument("project")
    vacuum.add_argument("-y", "--yes", action="store_true")
    vacuum.set_defaults(func=cmd_vacuum)

    web = subparsers.add_parser("web", help="run the local web UI")
    web.add_argument("project")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=8765)
    web.add_argument("--reload", action="store_true")
    web.add_argument(
        "--readonly",
        action="store_true",
        help="open the project read-only and hide edit controls",
    )
    web.set_defaults(func=cmd_web)

    serp_import = subparsers.add_parser("serp-import", help="import SERP results")
    serp_import.add_argument("project")
    serp_import.add_argument("file")
    serp_import.add_argument("--engine", choices=("yandex", "google"), required=True)
    serp_import.add_argument("--top-n", type=int, default=10)
    serp_import.set_defaults(func=cmd_serp_import)

    serp_export = subparsers.add_parser("serp-export", help="export SERP results")
    serp_export.add_argument("project")
    serp_export.add_argument("-o", "--output", required=True)
    serp_export.add_argument("--group", type=int, default=None)
    serp_export.add_argument("--top-n", type=int, default=None)
    serp_export.set_defaults(func=cmd_serp_export)

    serp_top = subparsers.add_parser("serp-top", help="top SERP URLs")
    serp_top.add_argument("project")
    serp_top.add_argument("--group", type=int, default=None)
    serp_top.add_argument("--limit", type=int, default=100)
    serp_top.add_argument("--engine", choices=("yandex", "google"), default=None)
    serp_top.add_argument("--by-host", action="store_true")
    serp_top.add_argument("--json", action="store_true")
    serp_top.set_defaults(func=cmd_serp_top)

    stopwords = subparsers.add_parser("stopwords", help="stop-word lists")
    stopwords.add_argument("project")
    stopwords.add_argument("--list", type=int, default=None, help="show one list")
    stopwords.add_argument("--create", metavar="NAME", default=None)
    stopwords.add_argument("--add", type=int, metavar="LIST_ID", default=None)
    stopwords.add_argument("--word", action="append", default=[])
    stopwords.add_argument("--apply", type=int, metavar="LIST_ID", default=None)
    stopwords.add_argument(
        "--scope", choices=("all", "results", "clusters"), default="all"
    )
    stopwords.add_argument(
        "--wordform", choices=("partial", "full", "none"), default="partial"
    )
    stopwords.add_argument("--delete", action="store_true")
    stopwords.add_argument("--json", action="store_true")
    stopwords.set_defaults(func=cmd_stopwords)

    duplicates = subparsers.add_parser("duplicates", help="find or mark duplicates")
    duplicates.add_argument("project")
    duplicates.add_argument("--mode", choices=("general", "exact"), default="general")
    duplicates.add_argument(
        "--scope", choices=("all", "results", "clusters"), default="all"
    )
    duplicates.add_argument("--exclude-word", action="append", default=[])
    duplicates.add_argument("--mark", action="store_true")
    duplicates.add_argument(
        "--keep", choices=("top", "bottom", "first", "last"), default="top"
    )
    duplicates.add_argument("--delete", action="store_true")
    duplicates.add_argument("--json", action="store_true")
    duplicates.set_defaults(func=cmd_duplicates)

    find = subparsers.add_parser("find", help="find phrases by text or regex")
    find.add_argument("project")
    find.add_argument("--query", required=True)
    find.add_argument("--regex", action="store_true")
    find.add_argument("--case-sensitive", action="store_true")
    find.add_argument("--scope", choices=("all", "results", "clusters"), default="all")
    find.add_argument("--json", action="store_true")
    find.set_defaults(func=cmd_find)

    replace = subparsers.add_parser("replace", help="replace phrase text")
    replace.add_argument("project")
    replace.add_argument("--query", required=True)
    replace.add_argument("--with", dest="replacement", required=True)
    replace.add_argument("--regex", action="store_true")
    replace.add_argument("--case-sensitive", action="store_true")
    replace.add_argument(
        "--scope", choices=("all", "results", "clusters"), default="all"
    )
    replace.add_argument("-y", "--yes", action="store_true")
    replace.set_defaults(func=cmd_replace)

    filter_cmd = subparsers.add_parser("filter", help="boolean phrase filter")
    filter_cmd.add_argument("project")
    filter_cmd.add_argument("--expression", required=True)
    filter_cmd.add_argument("--tab", choices=("results", "clusters"), default="results")
    filter_cmd.add_argument("--include-groups", action="store_true")
    filter_cmd.add_argument("--json", action="store_true")
    filter_cmd.set_defaults(func=cmd_filter)

    filter_params = subparsers.add_parser(
        "filter-params", help="filter by ParValueImp parameters"
    )
    filter_params.add_argument("project")
    filter_params.add_argument("--expression", required=True)
    filter_params.add_argument(
        "--tab", choices=("results", "clusters"), default="results"
    )
    filter_params.add_argument("--json", action="store_true")
    filter_params.set_defaults(func=cmd_filter_params)

    no_serp = subparsers.add_parser(
        "no-serp", help="phrases without collected SERP data"
    )
    no_serp.add_argument("project")
    no_serp.add_argument("--tab", choices=("results", "clusters"), default="results")
    no_serp.add_argument("--json", action="store_true")
    no_serp.set_defaults(func=cmd_no_serp)

    find_groups = subparsers.add_parser("find-groups", help="search group headings")
    find_groups.add_argument("project")
    find_groups.add_argument("--query", required=True)
    find_groups.add_argument(
        "--tab", choices=("results", "clusters"), default="results"
    )
    find_groups.add_argument("--json", action="store_true")
    find_groups.set_defaults(func=cmd_find_groups)

    mark = subparsers.add_parser("mark", help="mark or unmark phrases")
    mark.add_argument("project")
    mark_target = mark.add_mutually_exclusive_group(required=True)
    mark_target.add_argument("--phrase", action="append", type=int)
    mark_target.add_argument("--expression")
    mark.add_argument("--params", action="store_true", help="use filter-params grammar")
    mark.add_argument("--tab", choices=("results", "clusters"), default="results")
    mark.add_argument("--unmark", action="store_true")
    mark.set_defaults(func=cmd_mark)

    cluster = subparsers.add_parser("cluster", help="cluster phrases by SERP overlap")
    cluster.add_argument("project")
    cluster.add_argument("--mode", choices=("soft", "middle", "hard"), default="hard")
    cluster.add_argument("--strength", type=int, default=2)
    cluster.add_argument("--top-n", type=int, default=20)
    cluster_engine = cluster.add_mutually_exclusive_group()
    cluster_engine.add_argument(
        "--engine", choices=("yandex", "google"), default=DEFAULT_ENGINE
    )
    cluster_engine.add_argument(
        "--all-engines",
        action="store_true",
        help="explicitly union both engines (the oracle clusters one engine)",
    )
    cluster.add_argument("--group", type=int, default=None)
    cluster.add_argument("--marker", action="append", type=int, default=[])
    cluster.add_argument("--exclude", action="append", default=[])
    cluster.add_argument(
        "--site",
        default=None,
        help="cluster by the best-ranked URL of this host or host/path prefix",
    )
    cluster.add_argument("--no-migration", action="store_true")
    cluster.add_argument("--append", action="store_true")
    cluster.add_argument(
        "--scope",
        choices=("visible", "all"),
        default="visible",
        help="visible working set (original behavior) or every phrase",
    )
    cluster.add_argument("--dry-run", action="store_true")
    cluster.add_argument("-y", "--yes", action="store_true")
    cluster.add_argument("--json", action="store_true")
    cluster.set_defaults(func=cmd_cluster)

    positions = subparsers.add_parser("positions", help="list position columns")
    positions.add_argument("project")
    positions.add_argument("--json", action="store_true")
    positions.set_defaults(func=cmd_positions)

    positions_check = subparsers.add_parser(
        "positions-check", help="collect SERP data and record site positions"
    )
    positions_check.add_argument("project")
    positions_check.add_argument("--column", required=True)
    positions_check.add_argument("--phrase", action="append", required=True)
    positions_check.add_argument("--top-n", type=int, default=None)
    positions_check.add_argument("--region", default=None)
    positions_check.add_argument("--domain", default=None)
    positions_check.add_argument("--language", default=None)
    positions_check.add_argument("--device", default=None)
    _add_collect_common(positions_check)
    positions_check.set_defaults(func=cmd_positions_check)

    positions_import = subparsers.add_parser(
        "positions-import", help="import position history"
    )
    positions_import.add_argument("project")
    positions_import.add_argument("file")
    positions_import.add_argument(
        "--column",
        default=None,
        help="existing position column (default: the first configured one)",
    )
    positions_import.add_argument(
        "--column-name", dest="column", help=argparse.SUPPRESS
    )
    positions_import.add_argument(
        "--search-system", type=int, choices=(1, 2), default=None
    )
    positions_import.set_defaults(func=cmd_positions_import)

    positions_add = subparsers.add_parser(
        "positions-add-column", help="create a collected-position column"
    )
    positions_add.add_argument("project")
    positions_add.add_argument("--name", required=True)
    positions_add.add_argument("--url", default="")
    positions_add.add_argument("--top", type=int, default=10)
    positions_add.add_argument(
        "--engine", choices=("google", "yandex"), default="google"
    )
    positions_add.add_argument("--subdomain", action="store_true")
    positions_add.add_argument("--domain", default="")
    positions_add.add_argument("--region", type=int, default=0)
    positions_add.add_argument("--language", default="")
    positions_add.add_argument("--device", type=int, choices=(0, 1, 2), default=0)
    positions_add.set_defaults(func=cmd_positions_add_column)

    positions_report = subparsers.add_parser(
        "positions-report", help="export position history"
    )
    positions_report.add_argument("project")
    positions_report.add_argument("-o", "--output", required=True)
    positions_report.add_argument("--column", action="append", required=True)
    positions_report.set_defaults(func=cmd_positions_report)

    positions_duplicate = subparsers.add_parser(
        "positions-duplicate", help="duplicate a position column"
    )
    positions_duplicate.add_argument("project")
    positions_duplicate.add_argument("--name", required=True)
    positions_duplicate.add_argument("--new-name", required=True)
    positions_duplicate.add_argument("--copy-history", action="store_true")
    positions_duplicate.set_defaults(func=cmd_positions_duplicate)

    positions_history = subparsers.add_parser(
        "positions-history", help="extended position history"
    )
    positions_history.add_argument("project")
    positions_history.add_argument("--column", action="append", required=True)
    positions_history.add_argument("--phrase", action="append", type=int, default=None)
    positions_history.add_argument("--json", action="store_true")
    positions_history.set_defaults(func=cmd_positions_history)

    positions_url_parts = subparsers.add_parser(
        "positions-url-parts", help="positions grouped by URL part"
    )
    positions_url_parts.add_argument("project")
    positions_url_parts.add_argument("--column", required=True)
    positions_url_parts.add_argument(
        "--part", choices=("host", "path", "query"), default="host"
    )
    positions_url_parts.add_argument("--json", action="store_true")
    positions_url_parts.set_defaults(func=cmd_positions_url_parts)

    niche_top = subparsers.add_parser("niche-top", help="top thematic sites")
    niche_top.add_argument("project")
    niche_top.add_argument("--engine", choices=("yandex", "google"), default=None)
    niche_top.add_argument("--min", type=int, default=10)
    niche_top.add_argument("--limit", type=int, default=100)
    niche_top.add_argument("--json", action="store_true")
    niche_top.set_defaults(func=cmd_niche_top)

    niche_urls = subparsers.add_parser("niche-urls", help="top URLs for a group")
    niche_urls.add_argument("project")
    niche_target = niche_urls.add_mutually_exclusive_group(required=True)
    niche_target.add_argument("--group", type=int)
    niche_target.add_argument("--cluster", type=int)
    niche_urls.add_argument("--engine", choices=("yandex", "google"), default="google")
    niche_urls.add_argument("--top-n", type=int, default=10)
    niche_urls.add_argument("--json", action="store_true")
    niche_urls.set_defaults(func=cmd_niche_urls)

    niche_phrase = subparsers.add_parser("niche-phrase", help="top URLs for one phrase")
    niche_phrase.add_argument("project")
    niche_phrase.add_argument("--phrase", type=int, required=True)
    niche_phrase.add_argument(
        "--engine", choices=("yandex", "google"), default="google"
    )
    niche_phrase.add_argument("--top-n", type=int, default=10)
    niche_phrase.add_argument("--json", action="store_true")
    niche_phrase.set_defaults(func=cmd_niche_phrase)

    kc4_read = subparsers.add_parser("kc4-read", help="inspect a Key Collector 4 file")
    kc4_read.add_argument("file")
    kc4_read.add_argument("--json", action="store_true")
    kc4_read.set_defaults(func=cmd_kc4_read)

    kc4_import = subparsers.add_parser(
        "kc4-import", help="import a Key Collector 4 file"
    )
    kc4_import.add_argument("project")
    kc4_import.add_argument("file")
    kc4_import.add_argument("--parent", type=int, default=0)
    kc4_import.set_defaults(func=cmd_kc4_import)

    export_kc_xml = subparsers.add_parser(
        "export-kc-xml", help="export Key Collector XML"
    )
    export_kc_xml.add_argument("project")
    export_kc_xml.add_argument("-o", "--output", required=True)
    export_kc_xml.add_argument("--group", type=int, default=None)
    export_kc_xml.add_argument("--marked-only", action="store_true")
    export_kc_xml.set_defaults(func=cmd_export_kc_xml)

    export_vendor = subparsers.add_parser(
        "export-vendor", help="export the vendor three-sheet XLSX"
    )
    export_vendor.add_argument("project")
    export_vendor.add_argument("-o", "--output", required=True)
    export_vendor.add_argument("--marked-only", action="store_true")
    export_vendor.set_defaults(func=cmd_export_vendor)

    export_top_urls = subparsers.add_parser(
        "export-top-urls", help="export TOP URLs for a group or cluster"
    )
    export_top_urls.add_argument("project")
    export_top_urls.add_argument("-o", "--output", required=True)
    export_top_target = export_top_urls.add_mutually_exclusive_group(required=True)
    export_top_target.add_argument("--group", type=int)
    export_top_target.add_argument("--cluster", type=int)
    export_top_urls.add_argument(
        "--engine", choices=("yandex", "google"), default="google"
    )
    export_top_urls.add_argument("--top-n", type=int, default=10)
    export_top_urls.set_defaults(func=cmd_export_top_urls)

    niche_details = subparsers.add_parser(
        "niche-details", help="TOP URLs with phrase-position details"
    )
    niche_details.add_argument("project")
    niche_details_target = niche_details.add_mutually_exclusive_group(required=True)
    niche_details_target.add_argument("--group", type=int)
    niche_details_target.add_argument("--cluster", type=int)
    niche_details.add_argument(
        "--engine", choices=("yandex", "google"), default="google"
    )
    niche_details.add_argument("--top-n", type=int, default=10)
    niche_details.add_argument("--json", action="store_true")
    niche_details.set_defaults(func=cmd_niche_details)

    import_structure = subparsers.add_parser(
        "import-structure", help="import a tab-indented structure TXT"
    )
    import_structure.add_argument("project")
    import_structure.add_argument("file")
    import_structure.add_argument("--parent", type=int, default=0)
    import_structure.set_defaults(func=cmd_import_structure)

    merge = subparsers.add_parser("merge", help="merge another .kap project")
    merge.add_argument("project")
    merge.add_argument("source")
    merge.add_argument("--mapping", action="append", default=[])
    merge.set_defaults(func=cmd_merge)

    export_serp_vendor = subparsers.add_parser(
        "export-serp-vendor", help="export vendor-layout SERP CSV"
    )
    export_serp_vendor.add_argument("project")
    export_serp_vendor.add_argument("-o", "--output", required=True)
    export_serp_vendor.add_argument("--group", type=int, default=None)
    export_serp_vendor.add_argument("--top-n", type=int, default=None)
    export_serp_vendor.set_defaults(func=cmd_export_serp_vendor)

    collect_serp = subparsers.add_parser(
        "collect-serp", help="collect SERP data through XMLRiver"
    )
    collect_serp.add_argument("project")
    collect_serp.add_argument("--phrase", action="append", required=True)
    collect_serp.add_argument("--engine", choices=("yandex", "google"), required=True)
    collect_serp.add_argument("--top-n", type=int, default=10)
    collect_serp.add_argument("--group", type=int, default=None)
    collect_serp.add_argument("--region", default=None)
    collect_serp.add_argument("--domain", default=None)
    collect_serp.add_argument("--language", default=None)
    collect_serp.add_argument("--device", default=None)
    collect_serp.add_argument(
        "--recollect",
        action="store_true",
        help="overwrite phrases that already have SERP rows (vendor default: skip)",
    )
    collect_serp.add_argument("--dry-run", action="store_true")
    _add_collect_common(collect_serp)
    collect_serp.set_defaults(func=cmd_collect_serp)

    collect_wordstat = subparsers.add_parser(
        "collect-wordstat", help="collect Wordstat frequencies through XMLRiver"
    )
    collect_wordstat.add_argument("project")
    collect_wordstat.add_argument("--phrase", action="append", required=True)
    collect_wordstat.add_argument("--group", type=int, default=None)
    collect_wordstat.add_argument("--region", default=None)
    collect_wordstat.add_argument(
        "--pages", type=int, default=None, help="pages per phrase (default: SettingsDB)"
    )
    collect_wordstat.add_argument("--depth", type=int, default=None)
    collect_wordstat.add_argument(
        "--column-side", choices=("left", "right"), default="left"
    )
    collect_wordstat.add_argument("--freq-min", type=int, default=None)
    collect_wordstat.add_argument("--freq-max", type=int, default=None)
    collect_wordstat.add_argument("--column", default="P_N1")
    collect_wordstat.add_argument("--dry-run", action="store_true")
    _add_collect_common(collect_wordstat)
    collect_wordstat.set_defaults(func=cmd_collect_wordstat)

    collect_suggestions = subparsers.add_parser(
        "collect-suggestions", help="collect search suggestions through XMLRiver"
    )
    collect_suggestions.add_argument("project")
    collect_suggestions.add_argument("--seed", required=True)
    collect_suggestions.add_argument(
        "--engine", choices=("yandex", "google"), required=True
    )
    collect_suggestions.add_argument("--group", type=int, required=True)
    collect_suggestions.add_argument("--region", default=None)
    collect_suggestions.add_argument("--language", default=None)
    collect_suggestions.add_argument("--variant", action="append", default=[])
    collect_suggestions.add_argument("--dry-run", action="store_true")
    _add_collect_common(collect_suggestions)
    collect_suggestions.set_defaults(func=cmd_collect_suggestions)

    collect_questions = subparsers.add_parser(
        "collect-questions", help="collect similar questions through XMLRiver"
    )
    collect_questions.add_argument("project")
    collect_questions.add_argument("--phrase", action="append", required=True)
    collect_questions.add_argument(
        "--engine", choices=("yandex", "google"), required=True
    )
    collect_questions.add_argument("--group", type=int, required=True)
    collect_questions.add_argument("--region", default=None)
    collect_questions.add_argument("--language", default=None)
    collect_questions.add_argument("--domain", default=None)
    collect_questions.add_argument("--count", type=int, default=20)
    collect_questions.add_argument("--dry-run", action="store_true")
    _add_collect_common(collect_questions)
    collect_questions.set_defaults(func=cmd_collect_questions)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return an exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    if getattr(args, "column", None) is not None and args.command == "import":
        raw = str(args.column)
        if raw.lstrip("-").isdigit():
            args.column = int(raw)
    try:
        return int(args.func(args))
    except KapError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except ContentError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:  # pragma: no cover - interactive
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
