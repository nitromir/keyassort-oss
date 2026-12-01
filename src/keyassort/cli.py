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

from . import __version__, languages
from .db import CLUSTER_TAB, RESULT_TAB, KapError
from .kap import KapProject
from .models import Group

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


def _open(args: argparse.Namespace, readonly: bool | None = None) -> KapProject:
    mode = bool(getattr(args, "readonly", False)) if readonly is None else readonly
    return KapProject(args.project, readonly=mode)


# ----------------------------------------------------------------------
# commands
# ----------------------------------------------------------------------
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
        print(f"groups:    {stats['groups']} (top level: {stats['top_level_groups']}, "
              f"max depth: {stats['max_depth']}, empty: {stats['empty_groups']})")
        print(f"phrases:   {stats['phrases']} in the results tree, {stats['phrases_table']} in Phrases")
        print(
            f"clusters:  {stats['clusters']} ({stats['clustered_phrases']} clustered phrases, "
            f"{stats['unclustered_phrases']} in the not-grouped bucket)"
        )
        print(f"urls:      {stats['urls']}")
        if stats["languages"]:
            langs = ", ".join(f"{code}={count}" for code, count in stats["languages"].items())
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
        groups = project.groups(parent_id=args.parent, tab=args.tab, language=args.language)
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
            count = project.export_xlsx(destination, args.group, recursive=not args.no_recursive)
        else:
            count = project.export_csv(destination, args.group, recursive=not args.no_recursive)
        print(f"exported {count} phrase(s) to {destination}")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    with _open(args) as project:
        result = project.import_phrases(
            args.file,
            args.group,
            column=args.column,
            fmt=args.format,
            sheet=args.sheet,
        )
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
            targets = ", ".join(f"{code}={count}" for code, count in plan["targets"].items())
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
        print(
            "counts: "
            + ", ".join(f"{key}={value}" for key, value in counts.items())
        )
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
        print(f"vacuumed: {before / 1024 / 1024:.2f} MiB -> {after / 1024 / 1024:.2f} MiB "
              f"(saved {saved:.2f} MiB)")
        report = project.validate()
        print(f"integrity_check: {report['integrity_check']}")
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
        application = factory(str(project_path), readonly=args.readonly)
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
    parser.add_argument("--tab", choices=_TAB_CHOICES, default=default, help="tree to operate on")


def _add_readonly(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--readonly",
        action="store_true",
        help="open the project read-only (default for read commands)",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the ``ka`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="ka",
        description="Inspect and edit KeyAssort .kap keyword projects.",
    )
    parser.add_argument("--version", action="version", version=f"keyassort-oss {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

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
    groups.add_argument("--parent", type=int, default=None, help="only children of this group")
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
    export.add_argument("--no-recursive", action="store_true", help="only the given group")
    export.set_defaults(func=cmd_export)

    imp = subparsers.add_parser("import", help="import phrases from CSV or XLSX")
    imp.add_argument("project")
    imp.add_argument("file")
    imp.add_argument("--group", type=int, required=True)
    imp.add_argument("--column", default="0", help="column index or header name")
    imp.add_argument("--format", default=None, help="csv, tsv or xlsx (default: by suffix)")
    imp.add_argument("--sheet", default=None, help="worksheet name for XLSX")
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
    target.add_argument("--phrase", type=int, default=None, help="ResTable row id of a phrase")
    delete.add_argument("--recursive", action="store_true", help="delete the whole subtree")
    delete.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    _add_tab(delete)
    delete.set_defaults(func=cmd_delete)

    split = subparsers.add_parser("split-lang", help="split mixed-language groups")
    split.add_argument("project")
    split.add_argument("--min", type=int, default=5, help="minimum phrases per subgroup")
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
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:  # pragma: no cover - interactive
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
